"""Admin user-management: create/list/delete/reset-password, forgot-password,
credential-file recording, audit logging, and RBAC denials."""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel import col, select
from src.config import get_settings
from src.database import session_scope
from src.models import SystemLog, User


async def _system_logs(category: str | None = None) -> Sequence[SystemLog]:
    async with session_scope() as session:
        statement = select(SystemLog)
        if category is not None:
            statement = statement.where(col(SystemLog.category) == category)
        return (await session.exec(statement)).all()


async def _get_user(username: str) -> User | None:
    async with session_scope() as session:
        return (await session.exec(select(User).where(col(User.username) == username))).first()


def _last_password_for(username: str) -> str:
    """Return the most recently issued plaintext password for a username."""
    text = get_settings().admin_login_file.read_text(encoding="utf-8")
    blocks = text.split("# credential issued:")
    password = ""
    for block in blocks:
        if f"username: {username}\n" in block:
            for line in block.splitlines():
                if line.startswith("password:"):
                    password = line.split(":", 1)[1].strip()
    return password


async def test_create_user_records_credential_and_audit_log(client, admin_headers):
    response = await client.post(
        "/api/users",
        headers=admin_headers,
        json={"username": "alice", "password": "alicepass1", "role": "REGULAR"},
    )
    assert response.status_code == 201

    # Credential written to the (isolated) admin login file, never returned.
    assert "password" not in response.json()
    assert _last_password_for("alice") == "alicepass1"

    # Audit trail row exists, attributed to the acting admin.
    logs = await _system_logs("USER_ADMIN")
    create_logs = [log for log in logs if log.meta.get("action") == "create_user"]
    assert any(log.meta.get("target_username") == "alice" for log in create_logs)
    assert all(log.actor_id is not None for log in create_logs)


async def test_create_user_rbac_denied_for_regular(client, operator_headers):
    response = await client.post(
        "/api/users",
        headers=operator_headers,
        json={"username": "mallory", "password": "mallorypass1"},
    )
    assert response.status_code == 403


async def test_delete_user_happy_path_and_audit(client, admin_headers, operator_headers):
    operator = await _get_user("operator")
    assert operator is not None

    deleted = await client.delete(f"/api/users/{operator.id}", headers=admin_headers)
    assert deleted.status_code == 204
    assert await _get_user("operator") is None

    logs = await _system_logs("USER_ADMIN")
    assert any(log.meta.get("action") == "delete_user" for log in logs)


async def test_delete_user_blocks_self_delete(client, admin_headers):
    admin = await _get_user("admin")
    assert admin is not None
    response = await client.delete(f"/api/users/{admin.id}", headers=admin_headers)
    assert response.status_code == 400


async def test_delete_user_rbac_denied_for_regular(client, operator_headers, admin_headers):
    admin = await _get_user("admin")
    assert admin is not None
    response = await client.delete(f"/api/users/{admin.id}", headers=operator_headers)
    assert response.status_code == 403


async def test_delete_missing_user_404(client, admin_headers):
    response = await client.delete("/api/users/999999", headers=admin_headers)
    assert response.status_code == 404


async def test_reset_password_issues_new_working_credential(
    client, admin_headers, operator_headers, login
):
    operator = await _get_user("operator")
    assert operator is not None

    reset = await client.post(f"/api/users/{operator.id}/reset-password", headers=admin_headers)
    assert reset.status_code == 200
    assert "password" not in reset.json()  # plaintext never returned in the body

    # Old password stops working; the newly-issued one (from the login file) works.
    old = await client.post(
        "/api/auth/login", data={"username": "operator", "password": "operatorpass1"}
    )
    assert old.status_code == 401
    new_password = _last_password_for("operator")
    assert new_password and new_password != "operatorpass1"
    await login("operator", new_password)  # raises if it does not succeed

    refreshed = await _get_user("operator")
    assert refreshed is not None and refreshed.must_change_password is True

    logs = await _system_logs("USER_ADMIN")
    assert any(log.meta.get("action") == "reset_password" for log in logs)


async def test_reset_password_rbac_denied_for_regular(client, operator_headers):
    operator = await _get_user("operator")
    assert operator is not None
    response = await client.post(
        f"/api/users/{operator.id}/reset-password", headers=operator_headers
    )
    assert response.status_code == 403


async def test_forgot_password_flags_existing_without_enumeration(client, operator_headers):
    existing = await client.post("/api/auth/forgot-password", json={"username": "operator"})
    missing = await client.post("/api/auth/forgot-password", json={"username": "ghost"})
    assert existing.status_code == 200
    assert missing.status_code == 200
    # Identical response body -> no user enumeration.
    assert existing.json() == missing.json()

    flagged = await _get_user("operator")
    assert flagged is not None and flagged.reset_requested_at is not None
