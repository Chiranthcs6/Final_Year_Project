"""Shared pytest fixtures for the server suite.

Configures an isolated temp SQLite DB (via env, before any ``src`` import),
resets the schema per test, runs the app lifespan (which seeds the bootstrap
admin), and yields an httpx client bound to the ASGI app.
"""

from __future__ import annotations

import os
import pathlib
import tempfile

import httpx
import pytest
from asgi_lifespan import LifespanManager

_TMP = pathlib.Path(tempfile.mkdtemp(prefix="dhritvan-server-test-"))

os.environ.update(
    DHRITVAN_DATABASE_URL=f"sqlite+aiosqlite:///{_TMP}/test.db",
    DHRITVAN_WORKER_API_KEY="test-worker-key",
    DHRITVAN_BOOTSTRAP_ADMIN_USERNAME="admin",
    DHRITVAN_BOOTSTRAP_ADMIN_PASSWORD="adminpass123",
    DHRITVAN_STATION_LATITUDE="42.34",
    DHRITVAN_STATION_LONGITUDE="-71.09",
    DHRITVAN_STATION_ELEVATION_M="10",
    DHRITVAN_GUARD_BAND_SECONDS="60",
    DHRITVAN_LOG_LEVEL="WARNING",
    # Isolate credential-file writes and uploaded artifacts to the temp dir.
    DHRITVAN_ADMIN_LOGIN_FILE=f"{_TMP}/admin.login",
    DHRITVAN_ARTIFACT_DIR=f"{_TMP}/artifacts",
)

ADMIN_CREDENTIALS = ("admin", "adminpass123")
WORKER_KEY = "test-worker-key"

# A real ISS TLE so predictions run fully offline (no SatNOGS call needed).
ISS_TLE = {
    "name": "ISS (ZARYA)",
    "line1": "1 25544U 98067A   24007.54791667  .00016717  00000-0  30074-3 0  9993",
    "line2": "2 25544  51.6412 156.2604 0004960  90.1246 269.9807 15.49814556 34686",
}


@pytest.fixture
async def client():
    from sqlmodel import SQLModel
    from src.database import get_engine
    from src.main import app
    from src.rate_limit import get_login_rate_limiter

    get_login_rate_limiter().reset()  # isolate login-lockout state between tests

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)  # fresh schema per test

    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield http


@pytest.fixture
def login(client):
    async def _login(username: str, password: str) -> dict[str, str]:
        response = await client.post(
            "/api/auth/login", data={"username": username, "password": password}
        )
        response.raise_for_status()
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _login


@pytest.fixture
async def admin_headers(login):
    return await login(*ADMIN_CREDENTIALS)


@pytest.fixture
async def operator_headers(client, admin_headers, login):
    """Create a REGULAR 'operator' user (as admin) and return its auth headers."""
    response = await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "operator", "password": "operatorpass1", "role": "REGULAR"},
    )
    response.raise_for_status()
    return await login("operator", "operatorpass1")
