"""SystemLog table — durable audit trail of significant server events.

Complements loguru (rules.md §5): loguru is the operational stream, this table
is the queryable history surfaced on the dashboard (bookings, approvals,
preemptions, worker syncs). Contextual metadata lands in ``meta`` as JSON.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON
from sqlmodel import Field, SQLModel

from .enums import LogLevel


def _utcnow() -> datetime:
    # Naive UTC for consistent, tz-safe storage in SQLite (all times are UTC).
    return datetime.now(UTC).replace(tzinfo=None)


class SystemLog(SQLModel, table=True):
    """A single audited event."""

    __tablename__ = "system_logs"

    id: int | None = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=_utcnow, index=True, nullable=False)
    level: LogLevel = Field(default=LogLevel.INFO, index=True)
    category: str = Field(index=True)  # e.g. RBAC, OVERLAP, SYNC, SCHEDULER
    message: str
    meta: dict[str, object] = Field(default_factory=dict, sa_type=JSON)
    actor_id: int | None = Field(default=None, foreign_key="users.id", index=True)
