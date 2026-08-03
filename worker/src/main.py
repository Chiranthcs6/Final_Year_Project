"""Worker daemon entrypoint (Low-Power Raspberry Pi controller).

Run with:  ``python -m src.main``  (from within ``/worker``).

Wires structured logging, the offline cache, hardware drivers (real or mock per
config), the tracker, and the async scheduler, then idles on an asyncio event
until a shutdown signal — never a blocking loop (rules.md §5). On shutdown the
rotor is parked and all resources are released.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from loguru import logger

from .cache import ScheduleCache
from .client import SyncClient
from .config import WorkerSettings, get_settings
from .hardware.base import HardwareError, RotorDriver, RotorLimits, SDRDriver
from .hardware.rotor import MockRotor, YaesuG5500Rotor
from .hardware.sdr import MockSDR, SatDumpSDR
from .logging_config import configure_logging
from .scheduler import WorkerScheduler
from .tracker import PassTracker


def build_rotor(settings: WorkerSettings) -> RotorDriver:
    limits = RotorLimits(
        azimuth_min_deg=settings.azimuth_min_deg,
        azimuth_max_deg=settings.azimuth_max_deg,
        elevation_min_deg=settings.elevation_min_deg,
        elevation_max_deg=settings.elevation_max_deg,
        park_azimuth_deg=settings.park_azimuth_deg,
        park_elevation_deg=settings.park_elevation_deg,
    )
    if settings.rotor_use_mock:
        return MockRotor(limits)
    return YaesuG5500Rotor(
        port=settings.serial_port,
        baud_rate=settings.serial_baud_rate,
        limits=limits,
        timeout_seconds=settings.serial_timeout_seconds,
        max_retries=settings.serial_max_retries,
    )


def build_sdr(settings: WorkerSettings) -> SDRDriver:
    output_dir = str(settings.recording_output_dir)
    if settings.sdr_use_mock:
        return MockSDR(output_dir)
    return SatDumpSDR(
        binary=settings.satdump_binary,
        source=settings.sdr_source,
        sample_rate=settings.sdr_sample_rate,
        gain=settings.sdr_gain,
        output_dir=output_dir,
        bias=settings.sdr_bias,
        baseband_format=settings.sdr_baseband_format,
    )


async def run() -> None:
    settings = get_settings()
    configure_logging(settings)
    logger.bind(worker_id=settings.worker_id).info("Starting Dhritvan worker daemon")

    cache = ScheduleCache(settings.cache_path)
    await cache.connect()

    rotor = build_rotor(settings)
    sdr = build_sdr(settings)
    await rotor.connect()

    tracker = PassTracker(
        rotor=rotor,
        sdr=sdr,
        sample_rate=settings.sdr_sample_rate,
        gain=settings.sdr_gain,
        source=settings.sdr_source,
        output_dir=str(settings.recording_output_dir),
    )
    server = settings.server_base_url.rstrip("/")
    client = SyncClient(
        sync_url=settings.sync_url,
        telemetry_url=f"{server}/api/worker/telemetry",
        api_key=settings.worker_api_key.get_secret_value(),
        timeout=settings.sync_timeout_seconds,
        artifacts_base_url=f"{server}/api/worker/passes",
    )
    scheduler = WorkerScheduler(
        cache=cache, client=client, tracker=tracker, rotor=rotor, settings=settings
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    scheduler.start()
    try:
        await stop_event.wait()
    finally:
        logger.info("Shutdown requested; cleaning up")
        await scheduler.shutdown()
        try:
            await rotor.park()
        except HardwareError as exc:
            logger.error("Park on shutdown failed: {}", exc)
        await sdr.stop_recording()
        await rotor.close()
        await cache.close()
    logger.info("Worker daemon stopped")


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
