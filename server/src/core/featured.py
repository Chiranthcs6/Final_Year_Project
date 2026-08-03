"""Featured-satellite helpers (Task 6): query + toggle the public featured set.

Featured satellites are the runtime source of truth for "public" passes. These
helpers wrap the :class:`FeaturedSatellite` table and emit an audit row on every
toggle (rules.md §5). DB access in ``core`` mirrors ``core.scheduling``.
"""

from __future__ import annotations

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..models import FeaturedSatellite, User
from ..models.enums import LogLevel
from .scheduling import record_system_log


async def get_featured_norad_ids(session: AsyncSession) -> set[int]:
    """Return the set of NORAD ids currently marked featured."""
    rows = (await session.exec(select(col(FeaturedSatellite.norad_id)))).all()
    return set(rows)


async def is_featured(session: AsyncSession, norad_id: int) -> bool:
    return await session.get(FeaturedSatellite, norad_id) is not None


async def set_featured(
    session: AsyncSession, *, norad_id: int, admin: User, featured: bool
) -> bool:
    """Feature/unfeature a satellite. Returns True if state changed, False if no-op.

    Commits its own transaction (endpoint-level action).
    """
    existing = await session.get(FeaturedSatellite, norad_id)
    changed = False
    if featured and existing is None:
        session.add(FeaturedSatellite(norad_id=norad_id, featured_by_id=admin.id))
        changed = True
    elif not featured and existing is not None:
        await session.delete(existing)
        changed = True

    if changed:
        await record_system_log(
            session,
            level=LogLevel.INFO,
            category="SATELLITE_ADMIN",
            message=(
                f"Satellite {norad_id} "
                f"{'marked featured' if featured else 'unfeatured'}"
            ),
            meta={
                "action": "feature" if featured else "unfeature",
                "norad_id": norad_id,
            },
            actor_id=admin.id,
        )
        await session.commit()
    return changed
