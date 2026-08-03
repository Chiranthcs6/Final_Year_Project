"""Unit tests for password hashing, JWT handling, and admin credential seeding."""

from __future__ import annotations

import stat
import string

import pytest
from src.models.enums import UserRole
from src.security import (
    create_access_token,
    decode_access_token,
    generate_password,
    hash_password,
    verify_password,
    write_admin_login_file,
)


def test_password_hash_roundtrip():
    hashed = hash_password("s3cret-passphrase")
    assert hashed != "s3cret-passphrase"
    assert verify_password("s3cret-passphrase", hashed)
    assert not verify_password("wrong-password", hashed)


def test_password_over_72_bytes_is_handled():
    # bcrypt caps at 72 bytes; hashing/verifying must not raise.
    long_password = "p" * 200
    hashed = hash_password(long_password)
    assert verify_password(long_password, hashed)


def test_jwt_roundtrip_preserves_subject_and_role():
    token = create_access_token(username="alice", role=UserRole.ADMIN)
    payload = decode_access_token(token)
    assert payload.sub == "alice"
    assert payload.role is UserRole.ADMIN


def test_decode_invalid_token_raises_value_error():
    with pytest.raises(ValueError):
        decode_access_token("not-a-real-token")


def test_generate_password_is_random_and_urlsafe():
    a, b = generate_password(), generate_password()
    assert a != b
    assert len(a) >= 16
    allowed = set(string.ascii_letters + string.digits + "-_")
    assert set(a) <= allowed


def test_write_admin_login_file(tmp_path):
    path = tmp_path / "admin.login"
    write_admin_login_file(path, username="admin", password="s3cret-value")
    text = path.read_text()
    assert "username: admin" in text
    assert "password: s3cret-value" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
