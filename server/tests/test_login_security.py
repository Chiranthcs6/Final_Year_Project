"""Login brute-force lockout and password-strength enforcement."""

from __future__ import annotations

import pytest
from src.rate_limit import LoginRateLimiter


async def _fail_login(client, username: str = "admin", password: str = "wrong-pass"):
    return await client.post("/api/auth/login", data={"username": username, "password": password})


async def test_login_locks_out_after_repeated_failures(client):
    # Default policy: 5 attempts -> the 5th failure triggers lockout (HTTP 429).
    for _ in range(4):
        assert (await _fail_login(client)).status_code == 401
    locked = await _fail_login(client)
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers

    # Even the correct password is refused while the lockout is in effect.
    blocked = await client.post(
        "/api/auth/login", data={"username": "admin", "password": "adminpass123"}
    )
    assert blocked.status_code == 429


async def test_successful_login_resets_failure_counter(client):
    for _ in range(4):
        assert (await _fail_login(client)).status_code == 401
    ok = await client.post(
        "/api/auth/login", data={"username": "admin", "password": "adminpass123"}
    )
    assert ok.status_code == 200
    # Counter cleared -> further failures start from zero (no immediate lockout).
    assert (await _fail_login(client)).status_code == 401


@pytest.mark.parametrize(
    "password",
    ["onlyletters", "12345678", "password123", "short1"],
)
async def test_create_user_rejects_weak_passwords(client, admin_headers, password):
    response = await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "weakuser", "password": password},
    )
    assert response.status_code == 422


async def test_create_user_accepts_strong_password(client, admin_headers):
    response = await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "stronguser", "password": "Str0ngPass"},
    )
    assert response.status_code == 201


async def test_change_password_enforces_strength(client, admin_headers):
    response = await client.post(
        "/api/auth/change-password",
        headers=admin_headers,
        json={"current_password": "adminpass123", "new_password": "nodigitshere"},
    )
    assert response.status_code == 422


def test_rate_limiter_lockout_expires_with_clock():
    """Unit test: lockout clears once the injected clock advances past it."""
    now = {"t": 1000.0}
    limiter = LoginRateLimiter(
        max_failures=3, window_seconds=60, lockout_seconds=30, clock=lambda: now["t"]
    )
    for _ in range(2):
        assert limiter.record_failure("bob") == 0.0
    assert limiter.record_failure("bob") == 30.0  # third failure locks out
    assert limiter.is_locked("bob")

    now["t"] += 31  # advance past the lockout window
    assert not limiter.is_locked("bob")
    assert limiter.seconds_until_unlock("bob") == 0.0
