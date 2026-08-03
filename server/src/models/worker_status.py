"""WorkerStatus table — latest heartbeat/telemetry from each edge worker.

Updated on every ``POST /api/worker/telemetry`` so the dashboard can show whether
the Raspberry Pi is online and how many passes it currently has cached.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class WorkerStatus(SQLModel, table=True):
    """One row per worker; upserted on each telemetry heartbeat."""

    __tablename__ = "worker_status"

    worker_id: str = Field(primary_key=True)
    last_seen: datetime = Field(default_factory=_utcnow, nullable=False)
    cached_pass_count: int = Field(default=0)
    tracking: bool = Field(default=False)
    note: str | None = Field(default=None)
    # True once an online->offline transition has been recorded as a SystemLog
    # WARNING, so the alert fires exactly once per offline episode (not on every
    # dashboard poll). Reset to False when the worker is seen online again.
    alerted_offline: bool = Field(default=False)
