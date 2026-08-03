"""Scheduling service: booking creation, approval, and DB-applied conflict
resolution.

Bridges the pure :mod:`.overlap` engine to the database. EVERY booking — regular
user or Admin — is created PENDING_APPROVAL; nothing is auto-approved at booking
time (rules.md §3). Preemption/truncation runs only when an Admin explicitly
approves a pass, at which point the whole future APPROVED set is re-resolved
idempotently from each pass's immutable ``requested_*`` window, so admin priority
still wins any conflict — but at approval time, not silently at booking.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from loguru import logger
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..config import ServerSettings, get_settings
from ..models import Pass, PassRequester, SystemLog, User
from ..models.enums import LogLevel, PassPriority, PassStatus
from ..schemas import PassBookingRequest
from .overlap import ResolutionOutcome, SchedulingPass, resolve_schedule
from .predictor import predict_passes, sample_window
from .satellites import resolve_satellite_config
from .tle import TLE, get_tle


class NoPassPredictedError(RuntimeError):
    """No pass could be predicted within the requested horizon."""


class PassApprovalConflict(RuntimeError):
    """Approving this regular pass would clash with other regular pass(es).

    Carries the conflicting passes so the endpoint can surface them to the Admin,
    who must then decide knowingly (rather than the resolver deciding silently).
    """

    def __init__(self, pass_obj: Pass, conflicts: list[Pass]) -> None:
        self.pass_obj = pass_obj
        self.conflicts = conflicts
        names = ", ".join(f"#{c.id} ({c.satellite_name})" for c in conflicts)
        super().__init__(f"pass {pass_obj.id} conflicts with regular pass(es): {names}")


def _windows_conflict(
    a1: datetime, l1: datetime, a2: datetime, l2: datetime, *, guard_seconds: int
) -> bool:
    """True if two windows are closer than the guard band (i.e. contend for the antenna).

    Uses strict inequality so windows spaced *exactly* one guard band apart do
    NOT conflict (they are cleanly back-to-back).
    """
    guard = timedelta(seconds=guard_seconds)
    return a1 < (l2 + guard) and a2 < (l1 + guard)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _to_naive_utc(value: datetime) -> datetime:
    """Convert to naive UTC for tz-safe SQLite storage."""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _naive_utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def record_system_log(
    session: AsyncSession,
    *,
    level: LogLevel,
    category: str,
    message: str,
    meta: dict[str, object] | None = None,
    actor_id: int | None = None,
) -> None:
    """Persist an audit entry and mirror it to loguru (rules.md §5)."""
    meta = meta or {}
    session.add(
        SystemLog(level=level, category=category, message=message, meta=meta, actor_id=actor_id)
    )
    logger.bind(category=category, **meta).log(level.value, message)


async def create_pass_from_request(
    session: AsyncSession,
    *,
    user: User,
    request: PassBookingRequest,
    settings: ServerSettings | None = None,
) -> Pass:
    """Create a Pass from a booking request.

    ALL bookings — Admin included — are created PENDING_APPROVAL; none is
    auto-approved (rules.md §3). Priority is still derived from the booker (ADMIN
    vs REGULAR) so admin priority wins at approval time. Bookings for the same
    overhead event are merged into one shared Pass (see dedup below).
    """
    settings = settings or get_settings()
    requester_id = user.id
    if requester_id is None:
        raise ValueError("user must be persisted before booking a pass")

    config = resolve_satellite_config(
        request.norad_id,
        name=request.satellite_name,
        frequency_hz=request.frequency_hz,
        pipeline=request.pipeline,
    )

    if request.tle is not None:
        tle = TLE(
            name=request.tle.name,
            line1=request.tle.line1,
            line2=request.tle.line2,
            fetched_at=datetime.now(UTC),
        )
    else:
        tle = await get_tle(request.norad_id, settings=settings)

    if request.requested_aos is not None and request.requested_los is not None:
        aos = _as_utc(request.requested_aos)
        los = _as_utc(request.requested_los)
        if los <= aos:
            raise ValueError("requested_los must be after requested_aos")
        track_points, max_elevation = await sample_window(
            tle,
            latitude=settings.station_latitude,
            longitude=settings.station_longitude,
            elevation_m=settings.station_elevation_m,
            aos=aos,
            los=los,
        )
    else:
        now = datetime.now(UTC)
        horizon_end = now + timedelta(hours=settings.sync_horizon_hours)
        predicted = await predict_passes(
            tle,
            latitude=settings.station_latitude,
            longitude=settings.station_longitude,
            elevation_m=settings.station_elevation_m,
            start=now,
            end=horizon_end,
            min_elevation_deg=config.min_elevation_deg,
            max_passes=1,
        )
        if not predicted:
            raise NoPassPredictedError(
                f"no pass for NORAD {request.norad_id} within {settings.sync_horizon_hours}h"
            )
        first = predicted[0]
        aos, los = first.aos, first.los
        track_points, max_elevation = first.track_points, first.max_elevation_deg

    is_admin = user.is_admin
    aos_naive = _to_naive_utc(aos)
    los_naive = _to_naive_utc(los)

    # Dedup: a booking for the SAME overhead event (same satellite, overlapping
    # predicted window) as an existing pending/approved pass attaches the user as
    # a co-requester of that shared pass instead of creating a duplicate row. This
    # now applies to Admin bookings too — an Admin joining elevates the shared
    # pass to ADMIN priority so admin priority still wins at approval time.
    duplicate = await _find_duplicate_pass(
        session,
        norad_id=request.norad_id,
        aos=aos_naive,
        los=los_naive,
        guard_band_seconds=settings.guard_band_seconds,
    )
    if duplicate is not None:
        await _attach_corequester(session, pass_obj=duplicate, user=user)
        if is_admin and duplicate.priority is not PassPriority.ADMIN:
            duplicate.priority = PassPriority.ADMIN
            duplicate.updated_at = _naive_utcnow()
            await record_system_log(
                session,
                level=LogLevel.INFO,
                category="BOOKING",
                message=f"Shared pass {duplicate.id} elevated to ADMIN priority (admin joined)",
                meta={"pass_id": duplicate.id, "norad_id": duplicate.norad_id},
                actor_id=requester_id,
            )
        await session.commit()
        await session.refresh(duplicate)
        return duplicate

    # No auto-approval for anyone (rules.md §3): every booking starts pending and
    # only an explicit Admin approval flips it to APPROVED (and runs the resolver).
    pass_obj = Pass(
        satellite_name=config.name,
        norad_id=request.norad_id,
        frequency_hz=config.frequency_hz,
        pipeline=config.pipeline,
        tle_name=tle.name,
        tle_line1=tle.line1,
        tle_line2=tle.line2,
        requested_aos=aos_naive,
        requested_los=los_naive,
        aos=aos_naive,
        los=los_naive,
        max_elevation_deg=max_elevation,
        track_points=track_points,
        status=PassStatus.PENDING_APPROVAL,
        priority=PassPriority.ADMIN if is_admin else PassPriority.REGULAR,
        requested_by_id=requester_id,
        approved_by_id=None,
    )
    session.add(pass_obj)
    await session.flush()  # assign id

    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="BOOKING",
        message=f"Pass booked for {config.name} (NORAD {request.norad_id})",
        meta={
            "pass_id": pass_obj.id,
            "norad_id": request.norad_id,
            "priority": pass_obj.priority.value,
            "status": pass_obj.status.value,
        },
        actor_id=requester_id,
    )

    await session.commit()
    await session.refresh(pass_obj)
    return pass_obj


async def _find_duplicate_pass(
    session: AsyncSession,
    *,
    norad_id: int,
    aos: datetime,
    los: datetime,
    guard_band_seconds: int,
) -> Pass | None:
    """Return an existing pending/approved pass for the same overhead event, if any."""
    statement = select(Pass).where(
        col(Pass.norad_id) == norad_id,
        col(Pass.status).in_([PassStatus.PENDING_APPROVAL, PassStatus.APPROVED]),
    )
    for candidate in (await session.exec(statement)).all():
        if _windows_conflict(
            candidate.requested_aos,
            candidate.requested_los,
            aos,
            los,
            guard_seconds=guard_band_seconds,
        ):
            return candidate
    return None


async def _attach_corequester(session: AsyncSession, *, pass_obj: Pass, user: User) -> bool:
    """Attach ``user`` as an additional requester of ``pass_obj`` (no-op if already one)."""
    if pass_obj.id is None or user.id is None or pass_obj.requested_by_id == user.id:
        return False
    if await session.get(PassRequester, (pass_obj.id, user.id)) is not None:
        return False
    session.add(PassRequester(pass_id=pass_obj.id, user_id=user.id))
    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="BOOKING",
        message=f"User attached as co-requester of shared pass {pass_obj.id}",
        meta={"pass_id": pass_obj.id, "norad_id": pass_obj.norad_id, "shared": True},
        actor_id=user.id,
    )
    return True


async def detect_regular_conflicts(
    session: AsyncSession, *, pass_obj: Pass, settings: ServerSettings | None = None
) -> list[Pass]:
    """Return other REGULAR pending/approved passes that contend with ``pass_obj``.

    Peer conflicts an Admin should adjudicate knowingly. Admin-priority passes are
    excluded here — their automatic preemption is a separate hard rule (rules.md
    §3) handled by :func:`apply_conflict_resolution`.
    """
    settings = settings or get_settings()
    now = _naive_utcnow()
    statement = select(Pass).where(
        col(Pass.id) != pass_obj.id,
        col(Pass.priority) == PassPriority.REGULAR,
        col(Pass.status).in_([PassStatus.PENDING_APPROVAL, PassStatus.APPROVED]),
        col(Pass.requested_los) > now,
    )
    conflicts: list[Pass] = []
    for other in (await session.exec(statement)).all():
        if _windows_conflict(
            pass_obj.requested_aos,
            pass_obj.requested_los,
            other.requested_aos,
            other.requested_los,
            guard_seconds=settings.guard_band_seconds,
        ):
            conflicts.append(other)
    return conflicts


async def approve_pass(
    session: AsyncSession,
    *,
    pass_obj: Pass,
    admin: User,
    settings: ServerSettings | None = None,
    force: bool = False,
) -> Pass:
    """Admin approval: mark APPROVED and re-resolve conflicts.

    If approving would contend with another REGULAR pending/approved pass, raises
    :class:`PassApprovalConflict` (unless ``force``) so the Admin decides knowingly
    instead of the resolver silently truncating/preempting a peer.
    """
    settings = settings or get_settings()
    if pass_obj.status is not PassStatus.PENDING_APPROVAL:
        raise ValueError(f"pass {pass_obj.id} is not pending approval (status={pass_obj.status})")

    if not force:
        conflicts = await detect_regular_conflicts(session, pass_obj=pass_obj, settings=settings)
        if conflicts:
            raise PassApprovalConflict(pass_obj, conflicts)

    pass_obj.status = PassStatus.APPROVED
    pass_obj.approved_by_id = admin.id
    pass_obj.updated_at = _naive_utcnow()
    await session.flush()

    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="RBAC",
        message=f"Pass {pass_obj.id} approved",
        meta={"pass_id": pass_obj.id, "norad_id": pass_obj.norad_id},
        actor_id=admin.id,
    )
    await apply_conflict_resolution(session, settings=settings)

    await session.commit()
    await session.refresh(pass_obj)
    return pass_obj


async def reject_pass(session: AsyncSession, *, pass_obj: Pass, admin: User) -> Pass:
    """Admin rejection: terminal REJECTED state; never synced to the worker."""
    pass_obj.status = PassStatus.REJECTED
    pass_obj.updated_at = _naive_utcnow()
    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="RBAC",
        message=f"Pass {pass_obj.id} rejected",
        meta={"pass_id": pass_obj.id, "norad_id": pass_obj.norad_id},
        actor_id=admin.id,
    )
    await session.commit()
    await session.refresh(pass_obj)
    return pass_obj


async def apply_conflict_resolution(
    session: AsyncSession, *, settings: ServerSettings | None = None
) -> dict[str, int]:
    """Re-resolve all future APPROVED/PREEMPTED passes. Idempotent.

    Does NOT commit — the caller owns the transaction boundary.
    """
    settings = settings or get_settings()
    now = _naive_utcnow()

    statement = select(Pass).where(
        col(Pass.status).in_([PassStatus.APPROVED, PassStatus.PREEMPTED]),
        col(Pass.requested_los) > now,
    )
    result = await session.exec(statement)
    passes = list(result.all())

    scheduling_input: list[SchedulingPass] = []
    for pass_obj in passes:
        pass_id = pass_obj.id
        if pass_id is None:  # pragma: no cover - persisted rows always have ids
            continue
        scheduling_input.append(
            SchedulingPass(
                id=pass_id,
                aos=pass_obj.requested_aos,
                los=pass_obj.requested_los,
                priority=pass_obj.priority,
                order=pass_id,
            )
        )

    resolved = {
        r.id: r
        for r in resolve_schedule(
            scheduling_input, guard_band_seconds=settings.guard_band_seconds
        )
    }

    counts = {"kept": 0, "truncated": 0, "preempted": 0, "restored": 0}
    for pass_obj in passes:
        outcome = resolved.get(pass_obj.id) if pass_obj.id is not None else None
        if outcome is None:
            continue
        previous_status = pass_obj.status
        pass_obj.updated_at = now

        if outcome.outcome is ResolutionOutcome.PREEMPTED:
            pass_obj.status = PassStatus.PREEMPTED
            pass_obj.aos = pass_obj.requested_aos
            pass_obj.los = pass_obj.requested_los
            pass_obj.resolution_note = outcome.reason
            counts["preempted"] += 1
            if previous_status is not PassStatus.PREEMPTED:
                await record_system_log(
                    session,
                    level=LogLevel.WARNING,
                    category="OVERLAP",
                    message=f"Pass {pass_obj.id} preempted by higher-priority pass",
                    meta={"pass_id": pass_obj.id, "norad_id": pass_obj.norad_id},
                )
            continue

        # KEPT or TRUNCATED -> APPROVED with effective window.
        if outcome.aos is None or outcome.los is None:  # pragma: no cover - invariant
            continue
        pass_obj.status = PassStatus.APPROVED
        pass_obj.aos = _to_naive_utc(outcome.aos)
        pass_obj.los = _to_naive_utc(outcome.los)
        if outcome.outcome is ResolutionOutcome.TRUNCATED:
            pass_obj.resolution_note = outcome.reason
            counts["truncated"] += 1
            await record_system_log(
                session,
                level=LogLevel.WARNING,
                category="OVERLAP",
                message=f"Pass {pass_obj.id} truncated to respect guard band / priority",
                meta={"pass_id": pass_obj.id, "norad_id": pass_obj.norad_id},
            )
        else:
            pass_obj.resolution_note = None
            counts["kept"] += 1
        if previous_status is PassStatus.PREEMPTED:
            counts["restored"] += 1

    return counts
