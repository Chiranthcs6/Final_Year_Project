"""SDR drivers: SatDump subprocess recorder + an in-memory mock.

SatDump is launched headlessly via ``asyncio.create_subprocess_exec`` (never
blocking the event loop). ``stdout``/``stderr`` are actively drained by
background tasks to prevent OS pipe-buffer deadlocks, and the process is always
terminated cleanly at LOS inside a ``finally``/stop path (rules.md §6).

Mirrors legacy ``receive_signals.py``: try the live pipeline first, fall back to
raw baseband IQ recording (``satdump record --baseband_format``) if there is no
usable pipeline or live fails to start; supports the SDR bias-tee (``--bias``).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from loguru import logger

from .base import RecordingSpec, SDRDriver, SDRError

_TERMINATE_GRACE_SECONDS = 10.0
_STARTUP_PROBE_SECONDS = 2.0  # let a bad live pipeline fail fast before we trust it


class MockSDR(SDRDriver):
    """In-memory SDR for CI/dev — simulates a capture, touches a marker file."""

    def __init__(self, output_dir: str) -> None:
        self._output_dir = Path(output_dir)
        self._recording = False
        self._spec: RecordingSpec | None = None

    @property
    def is_recording(self) -> bool:
        return self._recording

    async def start_recording(self, spec: RecordingSpec) -> None:
        if self._recording:
            raise SDRError("MockSDR is already recording")
        self._output_dir.mkdir(parents=True, exist_ok=True)
        marker = self._output_dir / f"{spec.norad_id}_{spec.pass_id}.mock"
        await asyncio.to_thread(marker.write_text, f"recording {spec.satellite_name}")
        self._recording = True
        self._spec = spec
        logger.bind(
            norad_id=spec.norad_id, pipeline=spec.pipeline, freq=spec.frequency_hz
        ).info("MockSDR recording started for {}", spec.satellite_name)

    async def stop_recording(self) -> None:
        if not self._recording:
            return
        self._recording = False
        logger.bind(norad_id=self._spec.norad_id if self._spec else None).info(
            "MockSDR recording stopped"
        )
        self._spec = None


class SatDumpSDR(SDRDriver):
    """Runs SatDump (live pipeline, or baseband record) as a managed subprocess."""

    def __init__(
        self,
        *,
        binary: str,
        source: str,
        sample_rate: int,
        gain: float,
        output_dir: str,
        bias: bool = False,
        baseband_format: str = "ziq",
    ) -> None:
        self._binary = binary
        self._source = source
        self._sample_rate = sample_rate
        self._gain = gain
        self._output_dir = Path(output_dir)
        self._bias = bias
        self._baseband_format = baseband_format
        self._process: asyncio.subprocess.Process | None = None
        self._drain_tasks: list[asyncio.Task[None]] = []

    @property
    def is_recording(self) -> bool:
        return self._process is not None and self._process.returncode is None

    def _output_path(self, spec: RecordingSpec) -> Path:
        return self._output_dir / f"{spec.norad_id}_{spec.pass_id}"

    def _source_args(self, spec: RecordingSpec) -> list[str]:
        args = [
            "--source",
            self._source,
            "--samplerate",
            str(self._sample_rate),
            "--frequency",
            str(spec.frequency_hz or 0),
            "--gain",
            str(self._gain),
        ]
        if self._bias:
            args.append("--bias")
        return args

    def _build_live_args(self, spec: RecordingSpec) -> list[str]:
        return [
            self._binary,
            "live",
            spec.pipeline or "",
            str(self._output_path(spec)),
            *self._source_args(spec),
        ]

    def _build_baseband_args(self, spec: RecordingSpec) -> list[str]:
        return [
            self._binary,
            "record",
            str(self._output_path(spec)),
            *self._source_args(spec),
            "--baseband_format",
            self._baseband_format,
        ]

    async def start_recording(self, spec: RecordingSpec) -> None:
        if self.is_recording:
            raise SDRError("SatDump is already recording")
        self._output_dir.mkdir(parents=True, exist_ok=True)

        use_baseband = not spec.pipeline or spec.pipeline == "baseband"
        if not use_baseband:
            if await self._spawn(self._build_live_args(spec), mode="live"):
                logger.bind(
                    pid=self._process.pid if self._process else None,
                    norad_id=spec.norad_id,
                    pipeline=spec.pipeline,
                ).info("SatDump live recording started for {}", spec.satellite_name)
                return
            logger.warning("SatDump live failed to start; falling back to baseband")

        if not await self._spawn(self._build_baseband_args(spec), mode="baseband"):
            raise SDRError(f"failed to start SatDump recording for NORAD {spec.norad_id}")
        logger.bind(
            pid=self._process.pid if self._process else None, norad_id=spec.norad_id
        ).info("SatDump baseband recording started for {}", spec.satellite_name)

    async def _spawn(self, args: list[str], *, mode: str) -> bool:
        """Launch SatDump; return True if it is still running after a short probe."""
        try:
            self._process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
        except (OSError, ValueError) as exc:
            logger.error("Failed to launch SatDump ({}): {}", mode, exc)
            self._process = None
            return False

        self._drain_tasks = [
            asyncio.create_task(self._drain(self._process.stdout, "stdout")),
            asyncio.create_task(self._drain(self._process.stderr, "stderr")),
        ]
        await asyncio.sleep(_STARTUP_PROBE_SECONDS)
        if self._process.returncode is not None:  # exited during startup
            await self._cancel_drains()
            self._process = None
            return False
        return True

    async def _drain(self, stream: asyncio.StreamReader | None, name: str) -> None:
        """Continuously read a pipe so its buffer never fills (rules.md §6)."""
        if stream is None:
            return
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                logger.bind(stream=name).debug(
                    "satdump: {}", line.decode("utf-8", errors="replace").rstrip()
                )
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError) as exc:  # pragma: no cover - pipe teardown races
            logger.warning("Error draining SatDump {}: {}", name, exc)

    async def _cancel_drains(self) -> None:
        for task in self._drain_tasks:
            task.cancel()
        await asyncio.gather(*self._drain_tasks, return_exceptions=True)
        self._drain_tasks = []

    async def stop_recording(self) -> None:
        process = self._process
        if process is None:
            return
        try:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=_TERMINATE_GRACE_SECONDS)
                except TimeoutError:
                    logger.warning("SatDump did not exit gracefully; killing")
                    process.kill()
                    await process.wait()
        finally:
            await self._cancel_drains()
            self._process = None
            logger.info("SatDump recording stopped")
