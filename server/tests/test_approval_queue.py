"""Admin approval queue (GET /api/admin/approval-queue) — bucketing + RBAC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ISS_TLE


def booking(aos: datetime, los: datetime, *, norad_id: int = 25544) -> dict[str, object]:
    return {
        "norad_id": norad_id,
        "tle": ISS_TLE,
        "requested_aos": aos.isoformat(),
        "requested_los": los.isoformat(),
    }


async def _book(client, headers, aos, los, *, norad_id=25544) -> int:
    resp = await client.post(
        "/api/passes/book", headers=headers, json=booking(aos, los, norad_id=norad_id)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def test_approval_queue_buckets_pending_and_includes_admin(
    client, admin_headers, operator_headers
):
    # A clean top-of-the-hour base so bucketing (by hour) is predictable.
    hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=8)

    # Two regular pending passes in the SAME hour (distinct sats, non-overlapping).
    p1 = await _book(
        client, operator_headers, hour + timedelta(minutes=5), hour + timedelta(minutes=13),
        norad_id=40020,
    )
    p2 = await _book(
        client, operator_headers, hour + timedelta(minutes=30), hour + timedelta(minutes=38),
        norad_id=40021,
    )
    # An Admin pending booking two hours later — must appear in the queue too.
    admin_pass = await _book(
        client, admin_headers, hour + timedelta(hours=2, minutes=5),
        hour + timedelta(hours=2, minutes=13), norad_id=40022,
    )

    queue = (await client.get("/api/admin/approval-queue", headers=admin_headers)).json()

    # Locate each pass's bucket.
    bucket_of = {
        p["pass_id"]: (b["window_start"], b["window_end"])
        for b in queue
        for p in b["passes"]
    }
    assert bucket_of[p1] == bucket_of[p2]  # same hour -> same bucket
    assert bucket_of[admin_pass] != bucket_of[p1]  # different hour -> different bucket

    # Admin's own pending booking is present in the queue.
    all_ids = {p["pass_id"] for b in queue for p in b["passes"]}
    assert {p1, p2, admin_pass} <= all_ids

    # Buckets are time-ordered and windows are 1h wide by default.
    starts = [datetime.fromisoformat(b["window_start"]) for b in queue]
    assert starts == sorted(starts)
    for b in queue:
        span = datetime.fromisoformat(b["window_end"]) - datetime.fromisoformat(b["window_start"])
        assert span == timedelta(hours=1)


async def test_approval_queue_bucket_hours_param(client, operator_headers, admin_headers):
    # Anchor to a fixed future UTC midnight so a 24h bucket (aligned to epoch days)
    # deterministically contains both passes regardless of the current wall clock.
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        days=2
    )
    await _book(
        client,
        operator_headers,
        midnight + timedelta(hours=8),
        midnight + timedelta(hours=8, minutes=8),
        norad_id=40030,
    )
    await _book(
        client,
        operator_headers,
        midnight + timedelta(hours=10),
        midnight + timedelta(hours=10, minutes=8),
        norad_id=40031,
    )
    # With 1h buckets the two passes (2h apart) fall in different windows...
    hourly = (await client.get("/api/admin/approval-queue", headers=admin_headers)).json()
    assert len(hourly) == 2
    # ...but a 24h bucket collapses both into a single window.
    daily = (
        await client.get("/api/admin/approval-queue?bucket_hours=24", headers=admin_headers)
    ).json()
    assert len(daily) == 1
    assert len(daily[0]["passes"]) == 2


async def test_approval_queue_is_admin_only(client, operator_headers):
    denied = await client.get("/api/admin/approval-queue", headers=operator_headers)
    assert denied.status_code == 403
