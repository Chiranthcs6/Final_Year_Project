"""Featured-satellite behaviour (visibility model v2).

Featured satellites make *history* public: any authenticated user can see a
featured satellite's completed passes in observations, open their detail, and
download their artifacts — even if someone else booked them. Non-featured
history stays private to the requester(s) and Admins. Only Admins toggle the
flag, and toggling changes visibility of EXISTING history immediately.

(The upcoming schedule itself is fully public regardless of featured status —
that is covered in test_api.py.)
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ISS_TLE, WORKER_KEY

ISS_NORAD = 25544


def booking(aos: datetime, los: datetime) -> dict[str, object]:
    return {
        "norad_id": ISS_NORAD,
        "tle": ISS_TLE,
        "requested_aos": aos.isoformat(),
        "requested_los": los.isoformat(),
    }


async def _book(client, headers, hours_from_now: float) -> int:
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=hours_from_now)
    response = await client.post(
        "/api/passes/book", headers=headers, json=booking(base, base + timedelta(minutes=8))
    )
    assert response.status_code == 201
    return response.json()["id"]


async def _complete(client, pass_id: int) -> None:
    """Drive a booked (APPROVED) pass to COMPLETED via a worker telemetry report."""
    telemetry = {
        "worker_id": "rpi-featured",
        "cached_pass_count": 0,
        "tracking": False,
        "executions": [
            {
                "pass_id": pass_id,
                "norad_id": ISS_NORAD,
                "status": "COMPLETED",
                "detail": "tracked ok",
                "recorded_at": datetime.now(UTC).isoformat(),
            }
        ],
    }
    posted = await client.post(
        "/api/worker/telemetry", headers={"X-Worker-Key": WORKER_KEY}, json=telemetry
    )
    assert posted.status_code == 200


async def _upload_artifact(client, pass_id: int) -> None:
    resp = await client.post(
        f"/api/worker/passes/{pass_id}/artifacts",
        headers={"X-Worker-Key": WORKER_KEY},
        files=[("files", ("capture.bin", b"waterfall"))],
    )
    assert resp.status_code == 200


async def _observation_ids(client, headers) -> set[int]:
    return {o["id"] for o in (await client.get("/api/observations", headers=headers)).json()}


async def _status(client, path: str, headers) -> int:
    return (await client.get(path, headers=headers)).status_code


# --------------------------------------------------------------------------- #
# Catalog exposes is_featured + Admin-only toggle
# --------------------------------------------------------------------------- #


async def test_satellites_listing_includes_is_featured(client, admin_headers, operator_headers):
    listing = (await client.get("/api/satellites", headers=operator_headers)).json()
    assert listing, "catalog should not be empty"
    assert all("is_featured" in sat for sat in listing)
    assert all(sat["is_featured"] is False for sat in listing)  # nothing featured yet

    feat = await client.post(f"/api/satellites/{ISS_NORAD}/feature", headers=admin_headers)
    assert feat.status_code == 200
    assert feat.json()["is_featured"] is True

    listing2 = (await client.get("/api/satellites", headers=operator_headers)).json()
    iss = next(sat for sat in listing2 if sat["norad_id"] == ISS_NORAD)
    assert iss["is_featured"] is True


async def test_feature_toggle_is_admin_only(client, operator_headers, admin_headers):
    denied = await client.post(f"/api/satellites/{ISS_NORAD}/feature", headers=operator_headers)
    assert denied.status_code == 403
    denied2 = await client.post(
        f"/api/satellites/{ISS_NORAD}/unfeature", headers=operator_headers
    )
    assert denied2.status_code == 403

    on = await client.post(f"/api/satellites/{ISS_NORAD}/feature", headers=admin_headers)
    assert on.status_code == 200 and on.json()["is_featured"] is True
    off = await client.post(f"/api/satellites/{ISS_NORAD}/unfeature", headers=admin_headers)
    assert off.status_code == 200 and off.json()["is_featured"] is False


# --------------------------------------------------------------------------- #
# Featured history is public; toggling updates EXISTING history immediately
# --------------------------------------------------------------------------- #


async def test_featured_history_is_public_and_toggle_updates_existing(
    client, admin_headers, operator_headers
):
    # Admin books + approves + completes an ISS pass and uploads its artifact.
    admin_pass = await _book(client, admin_headers, hours_from_now=3)
    approve = await client.post(f"/api/passes/{admin_pass}/approve", headers=admin_headers)
    assert approve.status_code == 200
    await _complete(client, admin_pass)
    await _upload_artifact(client, admin_pass)

    detail = f"/api/passes/{admin_pass}"
    track = f"{detail}/groundtrack"
    arts = f"{detail}/artifacts"

    # ISS not featured yet -> completed pass is private history to the operator.
    assert admin_pass not in await _observation_ids(client, operator_headers)
    assert await _status(client, detail, operator_headers) == 404
    assert await _status(client, arts, operator_headers) == 404

    # Feature ISS -> the SAME existing completed pass becomes public.
    await client.post(f"/api/satellites/{ISS_NORAD}/feature", headers=admin_headers)
    assert admin_pass in await _observation_ids(client, operator_headers)
    assert await _status(client, detail, operator_headers) == 200
    assert await _status(client, track, operator_headers) == 200
    listed = await client.get(arts, headers=operator_headers)
    assert listed.status_code == 200 and listed.json()[0]["name"] == "capture.bin"

    # Unfeature -> it goes private again immediately.
    await client.post(f"/api/satellites/{ISS_NORAD}/unfeature", headers=admin_headers)
    assert admin_pass not in await _observation_ids(client, operator_headers)
    assert await _status(client, detail, operator_headers) == 404
    assert await _status(client, arts, operator_headers) == 404


async def test_non_featured_history_hidden_from_other_regular_user(
    client, admin_headers, operator_headers, login
):
    # operator books + completes a private ISS pass (ISS not featured).
    op_pass = await _book(client, operator_headers, hours_from_now=7)
    approve = await client.post(f"/api/passes/{op_pass}/approve", headers=admin_headers)
    assert approve.status_code == 200
    await _complete(client, op_pass)

    await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "observer2", "password": "observer2pass1", "role": "REGULAR"},
    )
    other = await login("observer2", "observer2pass1")

    # Another regular user sees neither the observation nor its detail/artifacts.
    assert op_pass not in await _observation_ids(client, other)
    assert await _status(client, f"/api/passes/{op_pass}", other) == 404
    assert await _status(client, f"/api/passes/{op_pass}/artifacts", other) == 404
    # ...but the owner still sees their own completed pass.
    assert op_pass in await _observation_ids(client, operator_headers)
    assert await _status(client, f"/api/passes/{op_pass}", operator_headers) == 200
