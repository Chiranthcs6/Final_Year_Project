"""Integration tests for the v0 feature batch: booking conflict preview, bulk
admin approve/reject, SatDump artifact upload/serving, worker offline alerting,
and the admin database backup endpoint."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlmodel import col, func, select
from src.database import session_scope
from src.models import SystemLog, WorkerStatus

from tests.conftest import ISS_TLE, WORKER_KEY


def booking(aos: datetime, los: datetime) -> dict[str, object]:
    return {
        "norad_id": 25544,
        "tle": ISS_TLE,
        "requested_aos": aos.isoformat(),
        "requested_los": los.isoformat(),
    }


async def _book(client, headers, aos: datetime, los: datetime) -> int:
    response = await client.post("/api/passes/book", headers=headers, json=booking(aos, los))
    assert response.status_code == 201
    return response.json()["id"]


# --------------------------------------------------------------------------- #
# Task 6 — booking conflict preview
# --------------------------------------------------------------------------- #


async def test_preview_reports_no_conflict_for_free_window(client, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    response = await client.post(
        "/api/passes/preview",
        headers=operator_headers,
        json={
            "requested_aos": base.isoformat(),
            "requested_los": (base + timedelta(minutes=8)).isoformat(),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] == "KEPT"
    assert body["would_conflict"] is False
    assert body["conflicts"] == []


async def test_preview_detects_admin_conflict(client, admin_headers, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=4)
    admin_pass_id = await _book(client, admin_headers, base, base + timedelta(minutes=12))
    # Preview compares against the committed (APPROVED) schedule, so approve first.
    approve = await client.post(f"/api/passes/{admin_pass_id}/approve", headers=admin_headers)
    assert approve.status_code == 200

    # Operator proposes a window fully inside the admin pass -> preempted preview.
    response = await client.post(
        "/api/passes/preview",
        headers=operator_headers,
        json={
            "requested_aos": (base + timedelta(minutes=2)).isoformat(),
            "requested_los": (base + timedelta(minutes=6)).isoformat(),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["would_conflict"] is True
    assert body["outcome"] in {"TRUNCATED", "PREEMPTED"}
    assert admin_pass_id in {c["pass_id"] for c in body["conflicts"]}


async def test_preview_requires_authentication(client):
    response = await client.post(
        "/api/passes/preview",
        json={
            "requested_aos": datetime.now(UTC).isoformat(),
            "requested_los": (datetime.now(UTC) + timedelta(minutes=8)).isoformat(),
        },
    )
    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# Task 7 — bulk approve / reject
# --------------------------------------------------------------------------- #


async def test_bulk_approve_reports_per_id(client, admin_headers, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=6)
    id1 = await _book(client, operator_headers, base, base + timedelta(minutes=8))
    id2 = await _book(
        client, operator_headers, base + timedelta(hours=2), base + timedelta(hours=2, minutes=8)
    )

    response = await client.post(
        "/api/passes/bulk-approve", headers=admin_headers, json={"pass_ids": [id1, id2, 999999]}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["succeeded"] == 2
    assert body["failed"] == 1
    by_id = {r["pass_id"]: r for r in body["results"]}
    assert by_id[id1]["ok"] and by_id[id1]["status"] == "APPROVED"
    assert by_id[999999]["ok"] is False and by_id[999999]["error"]


async def test_bulk_reject_and_already_resolved(client, admin_headers, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=8)
    id1 = await _book(client, operator_headers, base, base + timedelta(minutes=8))

    first = await client.post(
        "/api/passes/bulk-reject", headers=admin_headers, json={"pass_ids": [id1]}
    )
    assert first.json()["succeeded"] == 1
    assert first.json()["results"][0]["status"] == "REJECTED"

    # Rejecting an already-terminal pass reports a per-id failure, not a 500.
    second = await client.post(
        "/api/passes/bulk-reject", headers=admin_headers, json={"pass_ids": [id1]}
    )
    body = second.json()
    assert body["failed"] == 1
    assert "already resolved" in body["results"][0]["error"]


async def test_bulk_actions_rbac_denied_for_regular(client, operator_headers):
    response = await client.post(
        "/api/passes/bulk-approve", headers=operator_headers, json={"pass_ids": [1]}
    )
    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# Task 2 — SatDump artifact upload + serving
# --------------------------------------------------------------------------- #


async def test_artifact_upload_and_owner_download(client, admin_headers, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=10)
    pass_id = await _book(client, operator_headers, base, base + timedelta(minutes=8))

    upload = await client.post(
        f"/api/worker/passes/{pass_id}/artifacts",
        headers={"X-Worker-Key": WORKER_KEY},
        files=[("files", ("25544_capture.png", b"\x89PNG waterfall"))],
    )
    assert upload.status_code == 200
    assert any(a["name"] == "25544_capture.png" for a in upload.json())

    listing = await client.get(f"/api/passes/{pass_id}/artifacts", headers=operator_headers)
    assert listing.status_code == 200
    assert listing.json()[0]["name"] == "25544_capture.png"

    download = await client.get(
        f"/api/passes/{pass_id}/artifacts/25544_capture.png", headers=operator_headers
    )
    assert download.status_code == 200
    assert download.content == b"\x89PNG waterfall"

    # Admin can also fetch the listing.
    admin_list = await client.get(f"/api/passes/{pass_id}/artifacts", headers=admin_headers)
    assert admin_list.status_code == 200


async def test_artifact_upload_requires_worker_key(client, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=11)
    pass_id = await _book(client, operator_headers, base, base + timedelta(minutes=8))
    response = await client.post(
        f"/api/worker/passes/{pass_id}/artifacts",
        files=[("files", ("x.bin", b"data"))],
    )
    assert response.status_code == 401


async def test_artifact_upload_missing_pass_404(client):
    response = await client.post(
        "/api/worker/passes/999999/artifacts",
        headers={"X-Worker-Key": WORKER_KEY},
        files=[("files", ("x.bin", b"data"))],
    )
    assert response.status_code == 404


async def test_artifact_not_visible_to_other_regular_user(
    client, admin_headers, operator_headers, login
):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=12)
    pass_id = await _book(client, operator_headers, base, base + timedelta(minutes=8))
    await client.post(
        f"/api/worker/passes/{pass_id}/artifacts",
        headers={"X-Worker-Key": WORKER_KEY},
        files=[("files", ("cap.bin", b"data"))],
    )

    await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "intruder", "password": "intruder1", "role": "REGULAR"},
    )
    intruder = await login("intruder", "intruder1")
    denied = await client.get(f"/api/passes/{pass_id}/artifacts", headers=intruder)
    assert denied.status_code == 404


# --------------------------------------------------------------------------- #
# Task 5 — worker offline alerting
# --------------------------------------------------------------------------- #


async def _count_offline_logs() -> int:
    async with session_scope() as session:
        return (
            await session.exec(
                select(func.count())
                .select_from(SystemLog)
                .where(col(SystemLog.category) == "WORKER_OFFLINE")
            )
        ).one()


async def _backdate_worker(worker_id: str, seconds_ago: int) -> None:
    async with session_scope() as session:
        row = await session.get(WorkerStatus, worker_id)
        assert row is not None
        row.last_seen = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=seconds_ago)
        session.add(row)
        await session.commit()


async def test_worker_offline_transition_logged_once(client, admin_headers):
    await client.post(
        "/api/worker/telemetry",
        headers={"X-Worker-Key": WORKER_KEY},
        json={"worker_id": "rpi-1", "cached_pass_count": 0, "tracking": False, "executions": []},
    )
    await _backdate_worker("rpi-1", 10_000)

    first = await client.get("/api/worker/status", headers=admin_headers)
    assert first.status_code == 200
    rpi = next(w for w in first.json() if w["worker_id"] == "rpi-1")
    assert rpi["online"] is False
    assert await _count_offline_logs() == 1

    # A second poll must NOT duplicate the alert.
    await client.get("/api/worker/status", headers=admin_headers)
    assert await _count_offline_logs() == 1

    # Heartbeat re-arms the alert; going offline again logs a fresh warning.
    await client.post(
        "/api/worker/telemetry",
        headers={"X-Worker-Key": WORKER_KEY},
        json={"worker_id": "rpi-1", "cached_pass_count": 0, "tracking": False, "executions": []},
    )
    await _backdate_worker("rpi-1", 10_000)
    await client.get("/api/worker/status", headers=admin_headers)
    assert await _count_offline_logs() == 2


# --------------------------------------------------------------------------- #
# Task 8 — admin database backup
# --------------------------------------------------------------------------- #


async def test_admin_backup_returns_sqlite_snapshot(client, admin_headers):
    response = await client.get("/api/admin/backup", headers=admin_headers)
    assert response.status_code == 200
    # A valid SQLite database file starts with this 16-byte magic header.
    assert response.content.startswith(b"SQLite format 3\x00")


async def test_admin_backup_rbac_denied_for_regular(client, operator_headers):
    response = await client.get("/api/admin/backup", headers=operator_headers)
    assert response.status_code == 403
