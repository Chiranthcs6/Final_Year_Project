"""FeaturedSatellite table — Admin-curated "featured" satellites (Task 6).

A featured satellite (e.g. the ISS, or any prominent satellite the Admin picks)
is public: its passes are visible/viewable/trackable by every authenticated user
regardless of who scheduled them. This is the runtime source of truth for the
featured flag — the bundled catalog JSON stays read-only; toggling here changes
visibility of existing passes immediately, with no data re-creation.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    # Naive UTC for consistent, tz-safe storage in SQLite (all times are UTC).
    return datetime.now(UTC).replace(tzinfo=None)


class FeaturedSatellite(SQLModel, table=True):
    """One row per satellite the Admin has marked featured (keyed by NORAD id)."""

    __tablename__ = "featured_satellites"

    norad_id: int = Field(primary_key=True)
    featured_by_id: int | None = Field(default=None, foreign_key="users.id")
    featured_at: datetime = Field(default_factory=_utcnow, nullable=False)
