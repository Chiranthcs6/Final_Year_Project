"""Integration tests for the catalog + worker telemetry/status endpoints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ISS_TLE, WORKER_KEY


async def test_list_satellites(client, admin_headers):
    response = await client.get("/api/satellites", headers=admin_headers)
    assert response.status_code == 200
    satellites = response.json()
    by_id = {sat["norad_id"]: sat for sat in satellites}
    assert 25544 in by_id and 33591 in by_id  # ISS + NOAA 19
    assert by_id[25544]["frequency_hz"] == 145_800_000
    assert by_id[33591]["pipeline"] == "noaa_apt"


async def test_list_satellites_requires_auth(client):
    assert (await client.get("/api/satellites")).status_code == 401


async def test_list_pipelines(client, admin_headers):
    response = await client.get("/api/pipelines", headers=admin_headers)
    assert response.status_code == 200
    ids = {p["id"] for p in response.json()}
    assert "noaa_apt" in ids and "baseband" in ids


async def test_worker_telemetry_updates_status(client, admin_headers):
    payload = {
        "worker_id": "rpi-test",
        "cached_pass_count": 3,
        "tracking": True,
        "executions": [
            {
                "pass_id": 1,
                "norad_id": 25544,
                "status": "COMPLETED",
                "detail": "ok",
                "recorded_at": datetime.now(UTC).isoformat(),
            }
        ],
    }
    posted = await client.post(
        "/api/worker/telemetry", headers={"X-Worker-Key": WORKER_KEY}, json=payload
    )
    assert posted.status_code == 200 and posted.json()["ok"] is True

    status = await client.get("/api/worker/status", headers=admin_headers)
    assert status.status_code == 200
    workers = {w["worker_id"]: w for w in status.json()}
    assert "rpi-test" in workers
    assert workers["rpi-test"]["online"] is True
    assert workers["rpi-test"]["cached_pass_count"] == 3
    assert workers["rpi-test"]["tracking"] is True


async def test_worker_telemetry_requires_key(client):
    assert (
        await client.post("/api/worker/telemetry", json={"worker_id": "x"})
    ).status_code == 401


async def test_satellite_has_transmitter_field(client, admin_headers):
    satellites = (await client.get("/api/satellites", headers=admin_headers)).json()
    iss = next(s for s in satellites if s["norad_id"] == 25544)
    assert iss["transmitter"] == "ARISS Voice Repeater"
    assert iss["transmitter_status"] == "Active"


async def test_station_info(client, admin_headers):
    response = await client.get("/api/station", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert "latitude" in body and "guard_band_seconds" in body


async def test_observations_reflect_worker_execution(client, admin_headers):
    base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2)
    booking = {
        "norad_id": 25544,
        "tle": ISS_TLE,
        "requested_aos": base.isoformat(),
        "requested_los": (base + timedelta(minutes=8)).isoformat(),
    }
    created = (await client.post("/api/passes/book", headers=admin_headers, json=booking)).json()
    # Bookings are now pending for everyone; approve before the worker can run it.
    approved = await client.post(f"/api/passes/{created['id']}/approve", headers=admin_headers)
    assert approved.status_code == 200

    telemetry = {
        "worker_id": "rpi-obs",
        "cached_pass_count": 0,
        "tracking": False,
        "executions": [
            {
                "pass_id": created["id"],
                "norad_id": 25544,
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

    observations = {o["id"]: o for o in (await client.get(
        "/api/observations", headers=admin_headers
    )).json()}
    assert created["id"] in observations
    assert observations[created["id"]]["outcome"] == "GOOD"
