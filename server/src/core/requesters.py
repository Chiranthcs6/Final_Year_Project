"""Shared-pass requester read helpers (visibility model v2).

Answers "is this user a requester of this pass?" and "which passes has this user
(co-)requested?" for visibility checks, unioning the Pass's primary
``requested_by_id`` with the :class:`PassRequester` join table. Attaching a
co-requester happens in :mod:`.scheduling` (the booking flow) to keep the import
graph acyclic.
"""

from __future__ import annotations

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..models import Pass, PassRequester


async def is_requester(session: AsyncSession, *, pass_obj: Pass, user_id: int | None) -> bool:
    """True if ``user_id`` is the primary or an attached requester of ``pass_obj``."""
    if user_id is None or pass_obj.id is None:
        return False
    if pass_obj.requested_by_id == user_id:
        return True
    return await session.get(PassRequester, (pass_obj.id, user_id)) is not None


async def corequested_pass_ids(session: AsyncSession, user_id: int | None) -> set[int]:
    """Return pass ids the user is attached to via the join table (not primary)."""
    if user_id is None:
        return set()
    rows = (
        await session.exec(
            select(col(PassRequester.pass_id)).where(col(PassRequester.user_id) == user_id)
        )
    ).all()
    return set(rows)
