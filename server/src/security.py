"""Password hashing and JWT issuance/verification (rules.md §3).

RBAC is enforced at both the API layer (dependencies in ``api/deps.py``) and the
schema layer (default statuses in the models). This module owns the crypto.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import bcrypt
from jose import JWTError, jwt
from loguru import logger
from pydantic import BaseModel

from .config import ServerSettings, get_settings
from .models.enums import UserRole

# bcrypt only consumes the first 72 bytes of the secret and raises on longer
# inputs, so we truncate deterministically (extra chars add no entropy anyway).
_MAX_BCRYPT_BYTES = 72


def generate_password(nbytes: int = 16) -> str:
    """Return a strong URL-safe random password (~22 chars for 16 bytes).

    Guaranteed to satisfy :func:`validate_password_strength` (letter + digit)
    so server-issued credentials always pass the same policy users must meet.
    """
    while True:
        candidate = secrets.token_urlsafe(nbytes)
        if any(c.isalpha() for c in candidate) and any(c.isdigit() for c in candidate):
            return candidate


# A short deny-list of obviously weak passwords (compared case-insensitively).
# Not exhaustive — a cheap guard against the most common brute-force targets.
_COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "1234567890",
        "qwerty123",
        "letmein",
        "iloveyou",
        "admin123",
        "welcome1",
        "changeme",
        "passw0rd",
        "trustno1",
        "dragon123",
    }
)

_MIN_PASSWORD_LENGTH = 8


def validate_password_strength(password: str) -> None:
    """Raise ``ValueError`` if ``password`` fails the strength policy.

    Policy: at least 8 characters, at least one letter AND one digit, and not on
    the common-password deny-list. Callers surface the ``ValueError`` as a 422.
    """
    if len(password) < _MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {_MIN_PASSWORD_LENGTH} characters")
    if not any(c.isalpha() for c in password):
        raise ValueError("password must contain at least one letter")
    if not any(c.isdigit() for c in password):
        raise ValueError("password must contain at least one digit")
    if password.lower() in _COMMON_PASSWORDS:
        raise ValueError("password is too common; choose a less predictable one")


def write_admin_login_file(path: Path, *, username: str, password: str) -> None:
    """Write the generated initial admin credentials to ``path`` (mode 600)."""
    generated = datetime.now(UTC).isoformat(timespec="seconds")
    content = (
        "# Dhritvan Ground Station — initial admin credentials\n"
        f"# generated: {generated}\n"
        "# Log in at the dashboard, then change this password immediately.\n"
        "# You can delete this file once the password has been changed.\n\n"
        f"username: {username}\n"
        f"password: {password}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    _restrict_permissions(path)


def append_credential_record(
    path: Path, *, user_id: int | None, username: str, role: str, password: str
) -> None:
    """Append an issued-credential record to the admin login file (mode 600).

    Bootstrap writes the very first admin via :func:`write_admin_login_file`;
    every credential subsequently *issued* by the server (a newly created
    account, an admin-reset password) is appended here so the operator has a
    single, permission-restricted place to retrieve plaintext secrets. This is
    the ONLY place plaintext credentials are written — they are never logged
    (rules.md §5) nor returned in API responses.
    """
    issued = datetime.now(UTC).isoformat(timespec="seconds")
    record = (
        f"\n# credential issued: {issued}\n"
        f"user_id: {user_id}\n"
        f"username: {username}\n"
        f"role: {role}\n"
        f"password: {password}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    header = ""
    if not path.exists():
        header = (
            "# Dhritvan Ground Station — issued credentials\n"
            "# Owner-readable only. Delete records once the password has been rotated.\n"
        )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(header + record)
    _restrict_permissions(path)


def _restrict_permissions(path: Path) -> None:
    try:
        path.chmod(0o600)  # owner read/write only
    except OSError as exc:  # pragma: no cover - non-POSIX / permission edge cases
        logger.warning("Could not restrict permissions on {}: {}", path, exc)


class TokenPayload(BaseModel):
    """Decoded, validated JWT claims."""

    sub: str  # username
    role: UserRole
    exp: datetime


def _secret_bytes(plain_password: str) -> bytes:
    return plain_password.encode("utf-8")[:_MAX_BCRYPT_BYTES]


def hash_password(plain_password: str) -> str:
    return bcrypt.hashpw(_secret_bytes(plain_password), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_secret_bytes(plain_password), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    *,
    username: str,
    role: UserRole,
    settings: ServerSettings | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    settings = settings or get_settings()
    now = datetime.now(UTC)
    expire = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    claims: dict[str, object] = {
        "sub": username,
        "role": role.value,
        "iat": int(now.timestamp()),
        "exp": expire,
    }
    return jwt.encode(
        claims,
        settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str, settings: ServerSettings | None = None) -> TokenPayload:
    """Decode and validate a JWT. Raises ``ValueError`` on any failure."""
    settings = settings or get_settings()
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
        )
    except JWTError as exc:  # narrow: only jose decode/verify failures
        raise ValueError("invalid or expired token") from exc
    return TokenPayload.model_validate(raw)
