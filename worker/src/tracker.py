"""Single-pass tracking orchestration.

Drives the rotor along the pre-computed az/el track and runs the SDR capture for
one pass. Key guarantees:
  * uses ``asyncio.sleep`` between points — never ``time.sleep`` (rules.md §5),
  * per-point rotor errors are localized (logged + skipped) so one glitch never
    aborts the whole window (rules.md §4 / CLAUDE.md),
  * always stops the SDR and parks the rotor in ``finally`` (safe state; §4/§6).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from loguru import logger

from .hardware.base import (
    HardwareError,
    RecordingSpec,
    RotorBoundsError,
    RotorCommError,
    RotorDriver,
    RotorPosition,
    SDRDriver,
)
from .models import ExecutionRecord, ScheduledPass

if TYPE_CHECKING:
    from loguru import Logger

# Points already more than this far in the past are skipped (missed their slot).
_PAST_POINT_GRACE = timedelta(seconds=1)


class PassTracker:
    def __init__(
        self,
        *,
        rotor: RotorDriver,
        sdr: SDRDriver,
        sample_rate: int,
        gain: float,
        source: str,
        output_dir: str,
    ) -> None:
        self._rotor = rotor
        self._sdr = sdr
        self._sample_rate = sample_rate
        self._gain = gain
        self._source = source
        self._output_dir = output_dir

    def _recording_spec(self, pass_: ScheduledPass) -> RecordingSpec:
        return RecordingSpec(
            pass_id=pass_.pass_id,
            norad_id=pass_.norad_id,
            satellite_name=pass_.satellite_name,
            frequency_hz=pass_.frequency_hz,
            pipeline=pass_.pipeline,
            sample_rate=self._sample_rate,
            gain=self._gain,
            source=self._source,
            output_dir=self._output_dir,
        )

    async def track_pass(self, pass_: ScheduledPass) -> ExecutionRecord:
        log = logger.bind(pass_id=pass_.pass_id, norad_id=pass_.norad_id)
        started_at = datetime.now(UTC)
        if pass_.los <= started_at:
            log.warning("Pass LOS already passed; skipping")
            return self._record(pass_, "SKIPPED", "LOS in the past", started_at)

        status, detail = "FAILED", "unknown error"
        point_errors = 0
        try:
            await self._sdr.start_recording(self._recording_spec(pass_))
            for point in pass_.track_points:
                target_time = datetime.fromtimestamp(point.t, tz=UTC)
                if target_time < datetime.now(UTC) - _PAST_POINT_GRACE:
                    continue  # point already missed
                delay = (target_time - datetime.now(UTC)).total_seconds()
                if delay > 0:
                    await asyncio.sleep(delay)
                if datetime.now(UTC) >= pass_.los:
                    break
                try:
                    await self._rotor.move_to(RotorPosition(point.az, point.el))
                except (RotorBoundsError, RotorCommError) as exc:
                    point_errors += 1
                    log.warning("Skipping track point (localized): {}", exc)
            status = "COMPLETED"
            detail = f"tracked {len(pass_.track_points)} points, {point_errors} skipped"
            log.info("Pass tracking complete ({} point errors)", point_errors)
        except HardwareError as exc:
            status, detail = "FAILED", f"hardware error: {exc}"
            log.error("Pass tracking failed: {}", exc)
        finally:
            await self._safe_stop(log)
        return self._record(pass_, status, detail, started_at)

    async def _safe_stop(self, log: Logger) -> None:
        try:
            await self._sdr.stop_recording()
        except HardwareError as exc:
            log.error("Error stopping SDR: {}", exc)
        try:
            await self._rotor.park()  # return to safe state (rules.md §4)
        except HardwareError as exc:
            log.error("Error parking rotor: {}", exc)

    @staticmethod
    def _record(
        pass_: ScheduledPass, status: str, detail: str, when: datetime
    ) -> ExecutionRecord:
        return ExecutionRecord(
            pass_id=pass_.pass_id,
            norad_id=pass_.norad_id,
            status=status,
            detail=detail,
            recorded_at=when,
        )
