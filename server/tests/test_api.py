"""Async integration tests for the server API: RBAC, booking lifecycle, Admin
preemption, and the worker sync endpoint."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ISS_TLE, WORKER_KEY


def booking(aos: datetime, los: datetime, *, norad_id: int = 25544) -> dict[str, object]:
    return {
        "norad_id": norad_id,
        "tle": ISS_TLE,
        "requested_aos": aos.isoformat(),
        "requested_los": los.isoformat(),
    }


async def test_health_and_root(client):
    assert (await client.get("/health")).json()["status"] == "ok"
    assert "service" in (await client.get("/")).json()


async def test_login_me_and_rbac(client, admin_headers, operator_headers):
    me = await client.get("/api/auth/me", headers=admin_headers)
    assert me.status_code == 200
    assert me.json()["role"] == "ADMIN"

    # Regular user cannot create accounts (403).
    forbidden = await client.post(
        "/api/users", headers=operator_headers, json={"username": "x", "password": "xxxxxxxx"}
    )
    assert forbidden.status_code == 403

    # Unauthenticated access is rejected.
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_all_bookings_default_pending_including_admin(
    client, admin_headers, operator_headers
):
    """No auto-approval for anyone (rules.md §3): every booking starts PENDING."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2)

    reg = await client.post(
        "/api/passes/book",
        headers=operator_headers,
        json=booking(base, base + timedelta(minutes=10)),
    )
    assert reg.status_code == 201
    assert reg.json()["status"] == "PENDING_APPROVAL"
    assert reg.json()["priority"] == "REGULAR"
    # Catalog metadata resolved from NORAD id.
    assert reg.json()["satellite_name"] == "ISS (ZARYA)"
    assert reg.json()["frequency_hz"] == 145_800_000

    adm = await client.post(
        "/api/passes/book",
        headers=admin_headers,
        json=booking(base + timedelta(hours=1), base + timedelta(hours=1, minutes=10)),
    )
    assert adm.status_code == 201
    # Admin's own booking is PENDING too now — it carries ADMIN priority but is
    # NOT auto-approved.
    assert adm.json()["status"] == "PENDING_APPROVAL"
    assert adm.json()["priority"] == "ADMIN"
    assert adm.json()["approved_by_id"] is None


async def test_admin_preempts_and_truncates_then_syncs(client, admin_headers, operator_headers):
    """Admin priority preemption/truncation now fires at APPROVAL time (model v3).

    Uses three DIFFERENT satellites so bookings are not merged as one event; they
    still compete for the single antenna in overlapping time.
    """
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=3)
    adm_win = (base, base + timedelta(minutes=10))
    reg_inside = (base + timedelta(minutes=2), base + timedelta(minutes=8))
    reg_tail = (base + timedelta(minutes=9), base + timedelta(minutes=20))

    r_inside = await client.post(
        "/api/passes/book", headers=operator_headers, json=booking(*reg_inside, norad_id=40010)
    )
    r_tail = await client.post(
        "/api/passes/book", headers=operator_headers, json=booking(*reg_tail, norad_id=40011)
    )
    id_inside, id_tail = r_inside.json()["id"], r_tail.json()["id"]

    # Admin books its (pending) pass, then must knowingly approve it over the
    # conflicting regular requests (force past the surfaced 409).
    adm = await client.post(
        "/api/passes/book", headers=admin_headers, json=booking(*adm_win, norad_id=25544)
    )
    id_adm = adm.json()["id"]
    assert adm.json()["status"] == "PENDING_APPROVAL"

    approve_adm = await client.post(
        f"/api/passes/{id_adm}/approve", headers=admin_headers, params={"force": "true"}
    )
    assert approve_adm.status_code == 200

    # Approving the regular requests now lets the resolver apply admin priority.
    approve_inside = await client.post(f"/api/passes/{id_inside}/approve", headers=admin_headers)
    approve_tail = await client.post(f"/api/passes/{id_tail}/approve", headers=admin_headers)
    assert approve_inside.status_code == 200
    assert approve_tail.status_code == 200

    passes = {p["id"]: p for p in (await client.get("/api/passes", headers=admin_headers)).json()}
    assert passes[id_adm]["status"] == "APPROVED"
    assert passes[id_inside]["status"] == "PREEMPTED"
    assert passes[id_tail]["status"] == "APPROVED"

    # Truncated tail must start >= admin LOS + 60s guard band.
    tail_aos = datetime.fromisoformat(passes[id_tail]["aos"])
    adm_los = datetime.fromisoformat(passes[id_adm]["los"])
    assert (tail_aos - adm_los).total_seconds() >= 60
    assert passes[id_tail]["resolution_note"]

    # Worker sync serves only APPROVED passes, with raw TLE + track vectors.
    sync = await client.get("/api/worker/sync", headers={"X-Worker-Key": WORKER_KEY})
    assert sync.status_code == 200
    body = sync.json()
    synced_ids = {p["pass_id"] for p in body["passes"]}
    assert id_adm in synced_ids and id_tail in synced_ids
    assert id_inside not in synced_ids  # PREEMPTED never synced
    admin_item = next(p for p in body["passes"] if p["pass_id"] == id_adm)
    assert admin_item["tle"]["line1"].startswith("1 25544")
    assert len(admin_item["track_points"]) > 0


async def test_upcoming_schedule_is_public(client, admin_headers, operator_headers):
    """Visibility model v2: the upcoming schedule is public to any authenticated user."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=5)
    adm = await client.post(
        "/api/passes/book",
        headers=admin_headers,
        json=booking(base, base + timedelta(minutes=8)),
    )
    op = await client.post(
        "/api/passes/book",
        headers=operator_headers,
        json=booking(base + timedelta(hours=1), base + timedelta(hours=1, minutes=8)),
    )
    admin_pass_id, op_pass_id = adm.json()["id"], op.json()["id"]

    op_view = {p["id"] for p in (await client.get("/api/passes", headers=operator_headers)).json()}
    # A regular user now sees the whole station schedule, including the admin's pass.
    assert {admin_pass_id, op_pass_id} <= op_view


async def test_get_pass_by_id_and_rbac(client, admin_headers, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=9)
    op_pass = (
        await client.post(
            "/api/passes/book",
            headers=operator_headers,
            json=booking(base, base + timedelta(minutes=8)),
        )
    ).json()
    pid = op_pass["id"]
    # owner + admin can view; unknown -> 404
    assert (await client.get(f"/api/passes/{pid}", headers=operator_headers)).status_code == 200
    assert (await client.get(f"/api/passes/{pid}", headers=admin_headers)).status_code == 200
    assert (await client.get("/api/passes/999999", headers=admin_headers)).status_code == 404

    admin_pass = (
        await client.post(
            "/api/passes/book",
            headers=admin_headers,
            json=booking(base + timedelta(hours=1), base + timedelta(hours=1, minutes=8)),
        )
    ).json()
    # Upcoming passes are public (model v2): a regular user CAN open another
    # user's upcoming/approved pass. (History privacy is tested in test_featured.)
    allowed = await client.get(f"/api/passes/{admin_pass['id']}", headers=operator_headers)
    assert allowed.status_code == 200


async def test_pass_groundtrack(client, admin_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=10)
    created = (
        await client.post(
            "/api/passes/book",
            headers=admin_headers,
            json=booking(base, base + timedelta(minutes=8)),
        )
    ).json()
    response = await client.get(f"/api/passes/{created['id']}/groundtrack", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["current"] is not None
    assert -90 <= body["current"]["lat"] <= 90
    assert -180 <= body["current"]["lon"] <= 180
    assert len(body["points"]) > 10


async def test_change_password_flow(client, admin_headers):
    changed = await client.post(
        "/api/auth/change-password",
        headers=admin_headers,
        json={"current_password": "adminpass123", "new_password": "brand-new-pass-1"},
    )
    assert changed.status_code == 204

    old = await client.post(
        "/api/auth/login", data={"username": "admin", "password": "adminpass123"}
    )
    assert old.status_code == 401
    new = await client.post(
        "/api/auth/login", data={"username": "admin", "password": "brand-new-pass-1"}
    )
    assert new.status_code == 200


async def test_change_password_rejects_wrong_current(client, admin_headers):
    resp = await client.post(
        "/api/auth/change-password",
        headers=admin_headers,
        json={"current_password": "not-it", "new_password": "brand-new-pass-1"},
    )
    assert resp.status_code == 400


async def test_worker_sync_requires_valid_key(client):
    assert (await client.get("/api/worker/sync")).status_code == 401
    assert (
        await client.get("/api/worker/sync", headers={"X-Worker-Key": "wrong"})
    ).status_code == 401
    assert (
        await client.get("/api/worker/sync", headers={"X-Worker-Key": WORKER_KEY})
    ).status_code == 200
