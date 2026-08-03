"""User table + RBAC role (rules.md §3)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel

from .enums import UserRole


def _utcnow() -> datetime:
    # Naive UTC for consistent, tz-safe storage in SQLite (all times are UTC).
    return datetime.now(UTC).replace(tzinfo=None)


class User(SQLModel, table=True):
    """A ground-station account. Role governs all RBAC decisions."""

    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True, min_length=3, max_length=64)
    hashed_password: str
    role: UserRole = Field(default=UserRole.REGULAR)
    is_active: bool = Field(default=True)
    # Forces a password change on next login (set for the auto-generated admin).
    must_change_password: bool = Field(default=False)
    created_at: datetime = Field(default_factory=_utcnow, nullable=False)
    # Set when the account self-requests a password reset (forgot-password flow);
    # an Admin sees the flag and issues a new credential. Naive UTC.
    reset_requested_at: datetime | None = Field(default=None)

    @property
    def is_admin(self) -> bool:
        return self.role is UserRole.ADMIN
