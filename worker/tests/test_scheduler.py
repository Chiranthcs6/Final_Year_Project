"""Tests for the worker scheduler: online sync, offline fallback, pass
execution, and telemetry flushing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.models import ExecutionRecord
from src.scheduler import WorkerScheduler

from tests.conftest import FakeSyncClient, make_pass, make_payload, point


def _scheduler(cache, tracker, rotor, settings, client):
    return WorkerScheduler(
        cache=cache, client=client, tracker=tracker, rotor=rotor, settings=settings
    )


async def test_sync_once_online_populates_cache(cache, tracker, rotor, settings):
    now = datetime.now(UTC)
    pass_ = make_pass(1, now + timedelta(minutes=30), now + timedelta(minutes=40), [])
    scheduler = _scheduler(cache, tracker, rotor, settings, FakeSyncClient(make_payload([pass_])))

    await scheduler.sync_once()

    cached = await cache.get_upcoming_passes(now)
    assert [c.pass_id for c in cached] == [1]
    await scheduler.shutdown()


async def test_sync_once_offline_falls_back_to_cache(cache, tracker, rotor, settings):
    now = datetime.now(UTC)
    await cache.save_schedule(
        make_payload([make_pass(1, now + timedelta(minutes=30), now + timedelta(minutes=40), [])])
    )
    scheduler = _scheduler(cache, tracker, rotor, settings, FakeSyncClient(fail=True))

    await scheduler.sync_once()  # server down -> must NOT raise (offline autonomy)

    cached = await cache.get_upcoming_passes(now)
    assert [c.pass_id for c in cached] == [1]
    await scheduler.shutdown()


async def test_run_pass_records_execution(cache, tracker, rotor, settings):
    now = datetime.now(UTC)
    base = now + timedelta(seconds=0.3)
    pass_ = make_pass(7, base, base + timedelta(seconds=1), [point(base, 100.0, 20.0)])
    await cache.save_schedule(make_payload([pass_]))
    scheduler = _scheduler(cache, tracker, rotor, settings, FakeSyncClient(make_payload([pass_])))

    await scheduler._run_pass(7)

    executions = {record.pass_id: record for _, record in await cache.unsynced_executions()}
    assert 7 in executions and executions[7].status == "COMPLETED"
    await scheduler.shutdown()


async def test_upload_artifacts_ships_matching_capture_files(cache, tracker, rotor, settings):
    out = settings.recording_output_dir
    out.mkdir(parents=True, exist_ok=True)
    capture = out / "25544_4242.ziq"
    capture.write_bytes(b"iq-samples")
    client = FakeSyncClient(make_payload([]))
    scheduler = _scheduler(cache, tracker, rotor, settings, client)
    try:
        await scheduler._upload_artifacts(4242, 25544)
        assert len(client.uploaded) == 1
        pass_id, files = client.uploaded[0]
        assert pass_id == 4242
        assert capture in files
    finally:
        capture.unlink(missing_ok=True)
        await scheduler.shutdown()


async def test_send_telemetry_pushes_and_marks_synced(cache, tracker, rotor, settings):
    now = datetime.now(UTC)
    await cache.record_execution(
        ExecutionRecord(pass_id=1, norad_id=25544, status="COMPLETED", detail="ok", recorded_at=now)
    )
    client = FakeSyncClient(make_payload([]))
    scheduler = _scheduler(cache, tracker, rotor, settings, client)

    await scheduler._send_telemetry()

    assert len(client.pushed) == 1
    assert client.last_heartbeat is not None
    assert client.last_heartbeat["worker_id"] == settings.worker_id
    assert await cache.unsynced_executions() == []
    await scheduler.shutdown()
