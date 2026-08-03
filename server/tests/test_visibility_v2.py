"""Visibility model v2: shared-pass dedup and Admin-visible approval conflicts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ISS_TLE, WORKER_KEY

ISS_NORAD = 25544


def booking(aos: datetime, los: datetime, *, norad_id: int = ISS_NORAD) -> dict[str, object]:
    return {
        "norad_id": norad_id,
        "tle": ISS_TLE,  # ISS ephemeris is fine for offline sampling of any id
        "requested_aos": aos.isoformat(),
        "requested_los": los.isoformat(),
    }


async def _book(client, headers, aos, los, *, norad_id=ISS_NORAD) -> dict:
    resp = await client.post(
        "/api/passes/book", headers=headers, json=booking(aos, los, norad_id=norad_id)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _make_regular(client, admin_headers, login, username: str):
    await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": username, "password": f"{username}pass1", "role": "REGULAR"},
    )
    return await login(username, f"{username}pass1")


async def _observation_ids(client, headers) -> set[int]:
    return {o["id"] for o in (await client.get("/api/observations", headers=headers)).json()}


# --------------------------------------------------------------------------- #
# Shared-pass dedup (point 3)
# --------------------------------------------------------------------------- #


async def test_same_event_dedups_to_one_row_with_shared_requesters(
    client, admin_headers, operator_headers, login
):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=6)
    aos, los = base, base + timedelta(minutes=8)

    first = await _book(client, operator_headers, aos, los)
    # A second regular user requesting the SAME event lands on the SAME Pass row.
    userb = await _make_regular(client, admin_headers, login, "userb")
    second = await _book(client, userb, aos, los)
    assert second["id"] == first["id"]
    assert second["requested_by_id"] == first["requested_by_id"]  # primary unchanged

    # Only ONE pass row exists for that event.
    all_passes = (await client.get("/api/passes", headers=admin_headers)).json()
    iss_in_window = [p for p in all_passes if p["norad_id"] == ISS_NORAD]
    assert len(iss_in_window) == 1

    pid = first["id"]

    # One approval decision covers everyone attached; then complete the pass.
    approved = await client.post(f"/api/passes/{pid}/approve", headers=admin_headers)
    assert approved.status_code == 200
    telemetry = {
        "worker_id": "rpi-shared",
        "cached_pass_count": 0,
        "tracking": False,
        "executions": [
            {
                "pass_id": pid,
                "norad_id": ISS_NORAD,
                "status": "COMPLETED",
                "detail": "ok",
                "recorded_at": datetime.now(UTC).isoformat(),
            }
        ],
    }
    assert (
        await client.post(
            "/api/worker/telemetry", headers={"X-Worker-Key": WORKER_KEY}, json=telemetry
        )
    ).status_code == 200

    # Both the primary requester and the attached co-requester see the shared
    # history + detail + artifacts; an unrelated regular user does not.
    userc = await _make_regular(client, admin_headers, login, "userc")
    assert pid in await _observation_ids(client, operator_headers)
    assert pid in await _observation_ids(client, userb)
    assert pid not in await _observation_ids(client, userc)
    assert (await client.get(f"/api/passes/{pid}", headers=userb)).status_code == 200
    assert (await client.get(f"/api/passes/{pid}", headers=userc)).status_code == 404


async def test_different_satellite_same_window_is_not_deduped(client, operator_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=12)
    aos, los = base, base + timedelta(minutes=8)
    a = await _book(client, operator_headers, aos, los, norad_id=ISS_NORAD)
    b = await _book(client, operator_headers, aos, los, norad_id=40001)  # different satellite
    assert a["id"] != b["id"]  # genuinely different events -> two rows


async def test_admin_booking_merges_into_existing_regular_pass(
    client, admin_headers, operator_headers
):
    """An Admin booking the same event as a regular pending pass now merges (model v3)."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=8)
    aos, los = base, base + timedelta(minutes=8)

    reg = await _book(client, operator_headers, aos, los)  # regular pending
    adm = await _book(client, admin_headers, aos, los)  # admin books SAME event

    assert adm["id"] == reg["id"]  # merged into one row, not a second booking
    assert adm["requested_by_id"] == reg["requested_by_id"]  # primary stays the operator
    assert adm["priority"] == "ADMIN"  # admin joining elevates the shared pass

    # The Admin is now an attached requester: the approval queue lists both ids.
    admin_id = (await client.get("/api/auth/me", headers=admin_headers)).json()["id"]
    operator_id = (await client.get("/api/auth/me", headers=operator_headers)).json()["id"]
    queue = (await client.get("/api/admin/approval-queue", headers=admin_headers)).json()
    entry = next(
        p for bucket in queue for p in bucket["passes"] if p["pass_id"] == reg["id"]
    )
    assert set(entry["requester_ids"]) == {admin_id, operator_id}


async def test_admin_merge_alone_does_not_preempt_other_pending_pass(
    client, admin_headers, operator_headers
):
    """Merging an Admin into a regular pending pass must NOT, by itself, preempt or
    truncate any other pass — only an explicit approve_pass() does (model v3)."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=16)
    win = (base, base + timedelta(minutes=10))

    # P1: regular pending on satellite A. P2: an UNRELATED regular pending pass on
    # a different satellite whose window overlaps P1 in antenna time.
    p1 = await _book(client, operator_headers, *win, norad_id=ISS_NORAD)
    p2 = await _book(
        client,
        operator_headers,
        base + timedelta(minutes=2),
        base + timedelta(minutes=8),
        norad_id=40050,
    )
    assert p1["id"] != p2["id"]

    async def _status_of(pass_id: int) -> str:
        resp = await client.get(f"/api/passes/{pass_id}", headers=admin_headers)
        return resp.json()["status"]

    # Admin books the SAME event as P1 -> merges into P1 and elevates it to ADMIN.
    merged = await _book(client, admin_headers, *win, norad_id=ISS_NORAD)
    assert merged["id"] == p1["id"]
    assert merged["priority"] == "ADMIN"

    # The merge itself changes nothing but P1's own label: P1 is still pending
    # (not approved), and the unrelated P2 is untouched (NOT preempted/truncated).
    assert await _status_of(p1["id"]) == "PENDING_APPROVAL"
    assert await _status_of(p2["id"]) == "PENDING_APPROVAL"

    # Approving the (now ADMIN-priority) P1 still leaves the pending P2 alone —
    # the resolver only acts on APPROVED/PREEMPTED passes.
    forced = await client.post(
        f"/api/passes/{p1['id']}/approve", headers=admin_headers, params={"force": "true"}
    )
    assert forced.status_code == 200
    assert await _status_of(p2["id"]) == "PENDING_APPROVAL"

    # Only when P2 is itself explicitly approved does admin-priority preemption fire.
    approved = await client.post(f"/api/passes/{p2['id']}/approve", headers=admin_headers)
    assert approved.status_code == 200
    assert await _status_of(p2["id"]) == "PREEMPTED"


async def test_regular_user_cannot_reach_conflict_detail(client, operator_headers):
    """Conflict-detail (the approve 409 body) is admin-gated — regulars get 403 first."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=14)
    a = await _book(client, operator_headers, base, base + timedelta(minutes=10))
    denied = await client.post(f"/api/passes/{a['id']}/approve", headers=operator_headers)
    assert denied.status_code == 403  # never sees the conflict analysis


# --------------------------------------------------------------------------- #
# Overlapping DIFFERENT regular passes surface at approval (point 4)
# --------------------------------------------------------------------------- #


async def test_overlapping_regular_passes_surface_conflict_on_approval(
    client, admin_headers, operator_headers
):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=4)
    a = await _book(
        client, operator_headers, base, base + timedelta(minutes=10), norad_id=ISS_NORAD
    )
    b = await _book(
        client,
        operator_headers,
        base + timedelta(minutes=2),
        base + timedelta(minutes=8),
        norad_id=40002,  # different satellite, overlapping antenna time
    )
    assert a["id"] != b["id"]

    # Approving A while B (regular) overlaps must NOT silently resolve — 409 + detail.
    conflict = await client.post(f"/api/passes/{a['id']}/approve", headers=admin_headers)
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert b["id"] in {c["pass_id"] for c in detail["conflicts"]}

    # A is still pending (nothing was silently changed).
    assert (await client.get(f"/api/passes/{a['id']}", headers=admin_headers)).json()[
        "status"
    ] == "PENDING_APPROVAL"

    # The Admin can proceed knowingly with force=true.
    forced = await client.post(
        f"/api/passes/{a['id']}/approve", headers=admin_headers, params={"force": "true"}
    )
    assert forced.status_code == 200
    assert forced.json()["status"] == "APPROVED"


async def test_admin_priority_preemption_fires_at_approval_not_booking(
    client, admin_headers, operator_headers
):
    """Admin priority still preempts a regular pass — but only once approved (model v3)."""
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=20)
    reg = await _book(
        client, operator_headers, base, base + timedelta(minutes=8), norad_id=ISS_NORAD
    )
    admin_pass = await _book(
        client, admin_headers, base, base + timedelta(minutes=8), norad_id=40003
    )

    async def _status_of(pass_id: int) -> str:
        return (await client.get(f"/api/passes/{pass_id}", headers=admin_headers)).json()["status"]

    # Nothing is preempted at booking time — both sit pending.
    assert await _status_of(reg["id"]) == "PENDING_APPROVAL"
    assert await _status_of(admin_pass["id"]) == "PENDING_APPROVAL"

    # Admin approves its own (ADMIN-priority) pass first, forcing past the surfaced
    # regular conflict; the regular pass is still untouched until IT is approved.
    forced = await client.post(
        f"/api/passes/{admin_pass['id']}/approve", headers=admin_headers, params={"force": "true"}
    )
    assert forced.status_code == 200
    assert await _status_of(reg["id"]) == "PENDING_APPROVAL"

    # Approving the regular pass now runs the resolver -> admin priority wins.
    approved = await client.post(f"/api/passes/{reg['id']}/approve", headers=admin_headers)
    assert approved.status_code == 200
    assert await _status_of(reg["id"]) == "PREEMPTED"
    assert await _status_of(admin_pass["id"]) == "APPROVED"
