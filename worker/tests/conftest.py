"""Shared pytest fixtures for the worker suite.

Forces mock drivers and an isolated temp cache via env (before any ``src``
import), and provides builders + a fake sync client for deterministic tests.
"""

from __future__ import annotations

import os
import pathlib
import tempfile
from datetime import UTC, datetime

import httpx
import pytest

_TMP = pathlib.Path(tempfile.mkdtemp(prefix="dhritvan-worker-test-"))

os.environ.update(
    DHRITVAN_WORKER_ROTOR_USE_MOCK="true",
    DHRITVAN_WORKER_SDR_USE_MOCK="true",
    DHRITVAN_WORKER_CACHE_PATH=f"{_TMP}/cache.db",
    DHRITVAN_WORKER_RECORDING_OUTPUT_DIR=f"{_TMP}/recordings",
    DHRITVAN_WORKER_IDLE_PARK_TIMEOUT_MINUTES="60",
    DHRITVAN_WORKER_LOG_LEVEL="WARNING",
)

# Imported after env is configured (these modules don't read settings at import).
from src.client import SyncClient  # noqa: E402
from src.models import (  # noqa: E402
    ExecutionRecord,
    ScheduledPass,
    SyncPayload,
    TLEBlock,
    TrackPoint,
)


def point(when: datetime, az: float, el: float) -> TrackPoint:
    return TrackPoint(t=when.timestamp(), az=az, el=el)


def make_pass(
    pass_id: int,
    aos: datetime,
    los: datetime,
    points: list[TrackPoint],
    *,
    pipeline: str | None = None,
) -> ScheduledPass:
    return ScheduledPass(
        pass_id=pass_id,
        satellite_name="ISS (ZARYA)",
        norad_id=25544,
        aos=aos,
        los=los,
        max_elevation_deg=45.0,
        frequency_hz=145_800_000,
        pipeline=pipeline,
        tle=TLEBlock(name="ISS (ZARYA)", line1="1 25544U ...", line2="2 25544 ..."),
        track_points=points,
    )


def make_payload(
    passes: list[ScheduledPass], *, guard_band_seconds: int = 60
) -> SyncPayload:
    return SyncPayload(
        generated_at=datetime.now(UTC),
        horizon_hours=72,
        guard_band_seconds=guard_band_seconds,
        count=len(passes),
        passes=passes,
    )


class FakeSyncClient(SyncClient):
    """Stand-in for SyncClient with no real network (subclasses it for typing)."""

    def __init__(self, payload: SyncPayload | None = None, *, fail: bool = False) -> None:
        super().__init__(
            sync_url="http://test/sync",
            telemetry_url="http://test/telemetry",
            api_key="test",
            timeout=1.0,
        )
        self._payload = payload
        self._fail = fail
        self.pushed: list[ExecutionRecord] = []
        self.last_heartbeat: dict[str, object] | None = None
        self.uploaded: list[tuple[int, list[object]]] = []

    async def fetch_schedule(self) -> SyncPayload:
        if self._fail:
            raise httpx.ConnectError("server down")
        assert self._payload is not None
        return self._payload

    async def push_telemetry(
        self,
        *,
        worker_id: str,
        cached_pass_count: int,
        tracking: bool,
        executions: list[ExecutionRecord],
    ) -> bool:
        self.pushed.extend(executions)
        self.last_heartbeat = {
            "worker_id": worker_id,
            "cached_pass_count": cached_pass_count,
            "tracking": tracking,
        }
        return True

    async def upload_artifacts(self, *, pass_id: int, files: list[object]) -> bool:
        self.uploaded.append((pass_id, list(files)))
        return True


@pytest.fixture
def limits():
    from src.hardware.base import RotorLimits

    return RotorLimits(
        azimuth_min_deg=0.0,
        azimuth_max_deg=360.0,
        elevation_min_deg=0.0,
        elevation_max_deg=180.0,
        park_azimuth_deg=0.0,
        park_elevation_deg=0.0,
    )


@pytest.fixture
async def rotor(limits):
    from src.hardware.rotor import MockRotor

    driver = MockRotor(limits)
    await driver.connect()
    return driver


@pytest.fixture
def sdr(tmp_path):
    from src.hardware.sdr import MockSDR

    return MockSDR(str(tmp_path / "rec"))


@pytest.fixture
def tracker(rotor, sdr, tmp_path):
    from src.tracker import PassTracker

    return PassTracker(
        rotor=rotor,
        sdr=sdr,
        sample_rate=2_400_000,
        gain=40.0,
        source="rtlsdr",
        output_dir=str(tmp_path / "rec"),
    )


@pytest.fixture
async def cache(tmp_path):
    from src.cache import ScheduleCache

    store = ScheduleCache(tmp_path / "cache.db")
    await store.connect()
    yield store
    await store.close()


@pytest.fixture
def settings():
    from src.config import get_settings

    return get_settings()
