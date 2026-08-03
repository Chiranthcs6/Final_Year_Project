"""Tests for single-pass tracking: completion, bounds localization, auto-park,
and safe-state parking on failure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.hardware.base import RecordingSpec, RotorPosition, SDRDriver, SDRError
from src.tracker import PassTracker

from tests.conftest import make_pass, point


async def test_track_pass_completes_parks_and_localizes_bad_point(tracker, rotor, sdr, tmp_path):
    base = datetime.now(UTC) + timedelta(seconds=0.5)
    points = [
        point(base + timedelta(seconds=0.0), 100.0, 20.0),
        point(base + timedelta(seconds=0.3), 120.0, 250.0),  # out of bounds -> skipped
        point(base + timedelta(seconds=0.6), 140.0, 40.0),
    ]
    pass_ = make_pass(1, base, base + timedelta(seconds=1.5), points)

    record = await tracker.track_pass(pass_)

    assert record.status == "COMPLETED"
    assert "1 skipped" in record.detail
    assert await rotor.get_position() == RotorPosition(0.0, 0.0)  # auto-parked
    assert not sdr.is_recording
    assert (tmp_path / "rec" / "25544_1.mock").exists()


async def test_track_pass_skips_when_los_in_past(tracker, sdr):
    now = datetime.now(UTC)
    pass_ = make_pass(1, now - timedelta(minutes=10), now - timedelta(minutes=5), [])
    record = await tracker.track_pass(pass_)
    assert record.status == "SKIPPED"
    assert not sdr.is_recording  # never started


class _FailingSDR(SDRDriver):
    @property
    def is_recording(self) -> bool:
        return False

    async def start_recording(self, spec: RecordingSpec) -> None:
        raise SDRError("device unavailable")

    async def stop_recording(self) -> None:
        return None


async def test_track_pass_parks_on_hardware_failure(rotor, tmp_path):
    tracker = PassTracker(
        rotor=rotor,
        sdr=_FailingSDR(),
        sample_rate=2_400_000,
        gain=40.0,
        source="rtlsdr",
        output_dir=str(tmp_path),
    )
    await rotor.move_to(RotorPosition(200.0, 60.0))  # move away from home first
    base = datetime.now(UTC) + timedelta(seconds=0.2)
    pass_ = make_pass(1, base, base + timedelta(seconds=1),
                      [point(base, 100.0, 20.0)])

    record = await tracker.track_pass(pass_)

    assert record.status == "FAILED"
    assert await rotor.get_position() == RotorPosition(0.0, 0.0)  # parked despite failure
