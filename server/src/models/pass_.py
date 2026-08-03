"""Satellite Pass table — a booked/scheduled overpass to track.

Design note: ``requested_aos``/``requested_los`` capture the *immutable booking
intent*, while ``aos``/``los`` hold the *effective* window after conflict
resolution. Keeping both lets the resolver run idempotently (reset effective =
requested each pass, then re-apply preemption/truncation) and lets a truncated
pass be restored if the conflicting Admin pass is later removed.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON
from sqlmodel import Field, SQLModel

from .enums import PassPriority, PassStatus


def _utcnow() -> datetime:
    # Naive UTC for consistent, tz-safe storage in SQLite (all times are UTC).
    return datetime.now(UTC).replace(tzinfo=None)


class Pass(SQLModel, table=True):
    """One scheduled satellite pass (the unit synced to the worker)."""

    __tablename__ = "passes"

    id: int | None = Field(default=None, primary_key=True)

    # --- Target satellite ---
    satellite_name: str = Field(index=True)
    norad_id: int = Field(index=True)
    frequency_hz: int | None = Field(default=None)  # target downlink frequency
    pipeline: str | None = Field(default=None)  # SatDump pipeline name

    # --- Raw TLE block (served verbatim to the worker; worker never fetches) ---
    tle_name: str
    tle_line1: str
    tle_line2: str

    # --- Booking intent (immutable) ---
    requested_aos: datetime = Field(nullable=False)
    requested_los: datetime = Field(nullable=False)

    # --- Effective window after conflict resolution ---
    aos: datetime = Field(index=True, nullable=False)
    los: datetime = Field(nullable=False)
    max_elevation_deg: float | None = Field(default=None)

    # --- Pre-computed pointing vectors (worker does NO orbital math; rules.md §1) ---
    # Each element: {"t": unix-epoch-seconds UTC, "az": deg, "el": deg}
    track_points: list[dict[str, float]] = Field(default_factory=list, sa_type=JSON)

    # --- Scheduling state ---
    status: PassStatus = Field(default=PassStatus.PENDING_APPROVAL, index=True)
    priority: PassPriority = Field(default=PassPriority.REGULAR, index=True)
    resolution_note: str | None = Field(default=None)

    # --- Ownership / audit ---
    requested_by_id: int = Field(foreign_key="users.id", index=True)
    approved_by_id: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(default_factory=_utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=_utcnow, nullable=False)

    @property
    def effective_duration_seconds(self) -> float:
        return (self.los - self.aos).total_seconds()
