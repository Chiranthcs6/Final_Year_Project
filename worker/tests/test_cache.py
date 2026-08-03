"""Tests for the offline autonomy cache."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.models import ExecutionRecord

from tests.conftest import make_pass, make_payload, point


async def test_save_and_load_roundtrip(cache):
    now = datetime.now(UTC)
    p1 = make_pass(1, now + timedelta(minutes=5), now + timedelta(minutes=15),
                   [point(now + timedelta(minutes=5), 100.0, 20.0)])
    p2 = make_pass(2, now + timedelta(hours=1), now + timedelta(hours=1, minutes=10), [])
    await cache.save_schedule(make_payload([p1, p2]))

    loaded = await cache.get_upcoming_passes(now)
    assert [p.pass_id for p in loaded] == [1, 2]  # ordered by AOS
    assert loaded[0].track_points[0].az == 100.0
    assert loaded[0].frequency_hz == 145_800_000
    assert await cache.last_sync_at() is not None

    fetched = await cache.get_pass(2)
    assert fetched is not None and fetched.norad_id == 25544
    assert await cache.get_pass(999) is None


async def test_get_upcoming_filters_out_past_passes(cache):
    now = datetime.now(UTC)
    past = make_pass(1, now - timedelta(hours=2), now - timedelta(hours=1), [])
    future = make_pass(2, now + timedelta(minutes=10), now + timedelta(minutes=20), [])
    await cache.save_schedule(make_payload([past, future]))

    upcoming = await cache.get_upcoming_passes(now)
    assert [p.pass_id for p in upcoming] == [2]


async def test_save_schedule_replaces_previous(cache):
    now = datetime.now(UTC)
    await cache.save_schedule(make_payload([make_pass(1, now, now + timedelta(minutes=5), [])]))
    await cache.save_schedule(make_payload([make_pass(2, now, now + timedelta(minutes=5), [])]))
    ids = {p.pass_id for p in await cache.get_upcoming_passes(now - timedelta(hours=1))}
    assert ids == {2}


async def test_execution_log_sync_flow(cache):
    now = datetime.now(UTC)
    for pass_id in (1, 2):
        await cache.record_execution(
            ExecutionRecord(
                pass_id=pass_id, norad_id=25544, status="COMPLETED", detail="ok", recorded_at=now
            )
        )
    pending = await cache.unsynced_executions()
    assert len(pending) == 2

    await cache.mark_synced([execution_id for execution_id, _ in pending])
    assert await cache.unsynced_executions() == []
