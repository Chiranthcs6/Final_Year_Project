"""PassRequester join table — additional users attached to a shared Pass.

There is only one physical antenna, so two users asking for the *same* overhead
event (same satellite, overlapping predicted window) must share one Pass row
rather than create duplicates (visibility model v2). The Pass keeps its original
``requested_by_id`` as the primary requester for backward compatibility; every
*additional* interested user is recorded here. Both primary and attached
requesters are treated as owners for viewing detail / ground-track / artifacts.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    # Naive UTC for consistent, tz-safe storage in SQLite (all times are UTC).
    return datetime.now(UTC).replace(tzinfo=None)


class PassRequester(SQLModel, table=True):
    """One (pass, user) co-request link (composite primary key)."""

    __tablename__ = "pass_requesters"

    pass_id: int = Field(foreign_key="passes.id", primary_key=True)
    user_id: int = Field(foreign_key="users.id", primary_key=True)
    requested_at: datetime = Field(default_factory=_utcnow, nullable=False)
