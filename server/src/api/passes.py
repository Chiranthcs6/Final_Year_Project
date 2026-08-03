"""Pass booking / approval router (RBAC-enforced).

REGULAR users can book (→ PENDING_APPROVAL) and view their own passes; Admins can
book directly (→ APPROVED, ADMIN priority), approve/reject requests, and view all
passes (rules.md §3).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlmodel import col, select

from .. import artifacts
from ..core.featured import is_featured
from ..core.overlap import ResolutionOutcome, SchedulingPass, resolve_schedule
from ..core.predictor import ground_track
from ..core.requesters import is_requester
from ..core.scheduling import (
    NoPassPredictedError,
    PassApprovalConflict,
    approve_pass,
    create_pass_from_request,
    reject_pass,
)
from ..core.tle import TLE, TLEFetchError
from ..models import Pass, User
from ..models.enums import PassPriority, PassStatus, UserRole
from ..schemas import (
    ArtifactInfo,
    BulkPassRequest,
    BulkPassResponse,
    BulkPassResult,
    GeoPoint,
    GroundTrackResponse,
    PassBookingRequest,
    PassConflictInfo,
    PassPreviewRequest,
    PassPreviewResponse,
    PassRead,
)
from .deps import AdminUser, CurrentUser, SessionDep, SettingsDep

# Sentinel id/order for the not-yet-created pass in a read-only preview.
_PREVIEW_ID = 0
_PREVIEW_ORDER = 10**9

router = APIRouter(prefix="/api/passes", tags=["passes"])


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


@router.post("/book", response_model=PassRead, status_code=status.HTTP_201_CREATED)
async def book_pass(
    request: PassBookingRequest,
    session: SessionDep,
    current_user: CurrentUser,
    settings: SettingsDep,
) -> Pass:
    try:
        return await create_pass_from_request(
            session, user=current_user, request=request, settings=settings
        )
    except NoPassPredictedError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TLEFetchError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("", response_model=list[PassRead])
async def list_passes(
    session: SessionDep,
    _current_user: CurrentUser,
    status_filter: Annotated[PassStatus | None, Query(alias="status")] = None,
) -> Sequence[Pass]:
    """The station's shared, public upcoming schedule (visibility model v2).

    There is one physical antenna, so "what the station is doing next" is public:
    ANY authenticated user sees ALL passes here regardless of who booked them or
    whether the satellite is featured. Privacy applies to *history*
    (``GET /api/observations``) and capture artifacts, not this schedule.
    """
    statement = select(Pass)
    if status_filter is not None:
        statement = statement.where(col(Pass.status) == status_filter)
    statement = statement.order_by(col(Pass.aos))
    return (await session.exec(statement)).all()


@router.post("/preview", response_model=PassPreviewResponse)
async def preview_pass(
    request: PassPreviewRequest,
    session: SessionDep,
    current_user: CurrentUser,
    settings: SettingsDep,
) -> PassPreviewResponse:
    """Read-only conflict check for a proposed window — creates nothing.

    Runs the same resolver used at booking time against the currently APPROVED
    schedule, treating the proposal at the caller's own priority (ADMIN passes
    always win). Lets any user see whether/how their slot would be truncated or
    preempted before submitting a real booking (Task 6).
    """
    aos = _to_naive_utc(request.requested_aos)
    los = _to_naive_utc(request.requested_los)
    if los <= aos:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="requested_los must be after requested_aos",
        )

    now = datetime.now(UTC).replace(tzinfo=None)
    committed = (
        await session.exec(
            select(Pass).where(
                col(Pass.status) == PassStatus.APPROVED,
                col(Pass.los) > now,
            )
        )
    ).all()

    proposed_priority = PassPriority.ADMIN if current_user.is_admin else PassPriority.REGULAR
    scheduling_input = [
        SchedulingPass(id=p.id, aos=p.aos, los=p.los, priority=p.priority, order=p.id or 0)
        for p in committed
        if p.id is not None
    ]
    scheduling_input.append(
        SchedulingPass(
            id=_PREVIEW_ID, aos=aos, los=los, priority=proposed_priority, order=_PREVIEW_ORDER
        )
    )
    resolved = {r.id: r for r in resolve_schedule(
        scheduling_input, guard_band_seconds=settings.guard_band_seconds
    )}
    outcome = resolved[_PREVIEW_ID]

    guard = settings.guard_band_seconds
    conflicts = [
        PassConflictInfo(
            pass_id=p.id,
            satellite_name=p.satellite_name,
            priority=p.priority,
            aos=p.aos.replace(tzinfo=UTC),
            los=p.los.replace(tzinfo=UTC),
        )
        for p in committed
        if p.id is not None
        and (p.aos - timedelta(seconds=guard)) < los
        and (p.los + timedelta(seconds=guard)) > aos
    ]

    return PassPreviewResponse(
        outcome=outcome.outcome.value,
        would_conflict=outcome.outcome is not ResolutionOutcome.KEPT,
        requested_aos=request.requested_aos,
        requested_los=request.requested_los,
        effective_aos=outcome.aos.replace(tzinfo=UTC) if outcome.aos else None,
        effective_los=outcome.los.replace(tzinfo=UTC) if outcome.los else None,
        reason=outcome.reason,
        conflicts=conflicts,
    )


async def _get_pass_or_404(session: SessionDep, pass_id: int) -> Pass:
    pass_obj = await session.get(Pass, pass_id)
    if pass_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="pass not found")
    return pass_obj


_HISTORY_STATUSES = (PassStatus.COMPLETED, PassStatus.FAILED)


async def _can_view_pass(session: SessionDep, pass_obj: Pass, user: User) -> bool:
    """Detail / ground-track visibility (visibility model v2).

    Upcoming/scheduling passes (anything not executed) are public, matching the
    open schedule list. Executed *history* (COMPLETED/FAILED) is private: visible
    only to a requester (primary or co-requester), an Admin, or when the pass's
    satellite is featured.
    """
    if user.role is UserRole.ADMIN:
        return True
    if await is_requester(session, pass_obj=pass_obj, user_id=user.id):
        return True
    if await is_featured(session, pass_obj.norad_id):
        return True
    return pass_obj.status not in _HISTORY_STATUSES


async def _can_access_artifacts(session: SessionDep, pass_obj: Pass, user: User) -> bool:
    """Capture artifacts are always private history: requester / Admin / featured only."""
    if user.role is UserRole.ADMIN:
        return True
    if await is_requester(session, pass_obj=pass_obj, user_id=user.id):
        return True
    return await is_featured(session, pass_obj.norad_id)


async def _get_viewable_pass(session: SessionDep, pass_id: int, current_user: User) -> Pass:
    """Return the pass if the caller may view its detail/ground-track, else 404."""
    pass_obj = await session.get(Pass, pass_id)
    if pass_obj is None or not await _can_view_pass(session, pass_obj, current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="pass not found")
    return pass_obj


@router.get("/{pass_id}", response_model=PassRead)
async def get_pass(pass_id: int, session: SessionDep, current_user: CurrentUser) -> Pass:
    return await _get_viewable_pass(session, pass_id, current_user)


@router.get("/{pass_id}/groundtrack", response_model=GroundTrackResponse)
async def pass_ground_track(
    pass_id: int, session: SessionDep, current_user: CurrentUser, settings: SettingsDep
) -> GroundTrackResponse:
    """Live sub-satellite ground track (from the pass's stored TLE) for the map."""
    pass_obj = await _get_viewable_pass(session, pass_id, current_user)
    tle = TLE(
        name=pass_obj.tle_name,
        line1=pass_obj.tle_line1,
        line2=pass_obj.tle_line2,
        fetched_at=datetime.now(UTC),
    )
    now = datetime.now(UTC)
    points = await ground_track(tle, start=now, minutes=95, step_seconds=60)
    geo = [GeoPoint(t=p.t, lat=p.lat, lon=p.lon, alt_km=p.alt_km) for p in points]
    return GroundTrackResponse(
        norad_id=pass_obj.norad_id,
        generated_at=now,
        station_lat=settings.station_latitude,
        station_lon=settings.station_longitude,
        current=geo[0] if geo else None,
        points=geo,
    )


def _conflict_detail(exc: PassApprovalConflict) -> dict[str, object]:
    return {
        "message": str(exc),
        "pass_id": exc.pass_obj.id,
        "conflicts": [
            {
                "pass_id": c.id,
                "satellite_name": c.satellite_name,
                "requested_aos": c.requested_aos.replace(tzinfo=UTC).isoformat(),
                "requested_los": c.requested_los.replace(tzinfo=UTC).isoformat(),
                "requested_by_id": c.requested_by_id,
            }
            for c in exc.conflicts
        ],
    }


@router.post("/{pass_id}/approve", response_model=PassRead)
async def approve(
    pass_id: int,
    session: SessionDep,
    admin: AdminUser,
    settings: SettingsDep,
    force: Annotated[bool, Query()] = False,
) -> Pass:
    """Approve a pending pass. Surfaces regular-vs-regular conflicts as 409 unless
    ``force=true`` — so the Admin decides knowingly instead of the resolver acting
    silently (visibility model v2)."""
    pass_obj = await _get_pass_or_404(session, pass_id)
    try:
        return await approve_pass(
            session, pass_obj=pass_obj, admin=admin, settings=settings, force=force
        )
    except PassApprovalConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_conflict_detail(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{pass_id}/reject", response_model=PassRead)
async def reject(pass_id: int, session: SessionDep, admin: AdminUser) -> Pass:
    pass_obj = await _get_pass_or_404(session, pass_id)
    return await reject_pass(session, pass_obj=pass_obj, admin=admin)


@router.post("/bulk-approve", response_model=BulkPassResponse)
async def bulk_approve(
    payload: BulkPassRequest,
    session: SessionDep,
    admin: AdminUser,
    settings: SettingsDep,
    force: Annotated[bool, Query()] = False,
) -> BulkPassResponse:
    """Approve many passes at once (Admin). One bad id never fails the whole batch.

    A regular-vs-regular conflict is reported per-id (not applied) unless
    ``force=true``, mirroring the single-pass approve endpoint.
    """
    results: list[BulkPassResult] = []
    for pass_id in payload.pass_ids:
        pass_obj = await session.get(Pass, pass_id)
        if pass_obj is None:
            results.append(BulkPassResult(pass_id=pass_id, ok=False, error="pass not found"))
            continue
        try:
            approved = await approve_pass(
                session, pass_obj=pass_obj, admin=admin, settings=settings, force=force
            )
            results.append(BulkPassResult(pass_id=pass_id, ok=True, status=approved.status))
        except PassApprovalConflict as exc:
            results.append(BulkPassResult(pass_id=pass_id, ok=False, error=str(exc)))
        except ValueError as exc:
            results.append(BulkPassResult(pass_id=pass_id, ok=False, error=str(exc)))
    succeeded = sum(1 for r in results if r.ok)
    return BulkPassResponse(succeeded=succeeded, failed=len(results) - succeeded, results=results)


@router.post("/bulk-reject", response_model=BulkPassResponse)
async def bulk_reject(
    payload: BulkPassRequest, session: SessionDep, admin: AdminUser
) -> BulkPassResponse:
    """Reject many passes at once (Admin). Already-resolved passes report a reason."""
    results: list[BulkPassResult] = []
    for pass_id in payload.pass_ids:
        pass_obj = await session.get(Pass, pass_id)
        if pass_obj is None:
            results.append(BulkPassResult(pass_id=pass_id, ok=False, error="pass not found"))
            continue
        if pass_obj.status.is_terminal:
            results.append(
                BulkPassResult(
                    pass_id=pass_id,
                    ok=False,
                    status=pass_obj.status,
                    error=f"already resolved (status={pass_obj.status.value})",
                )
            )
            continue
        rejected = await reject_pass(session, pass_obj=pass_obj, admin=admin)
        results.append(BulkPassResult(pass_id=pass_id, ok=True, status=rejected.status))
    succeeded = sum(1 for r in results if r.ok)
    return BulkPassResponse(succeeded=succeeded, failed=len(results) - succeeded, results=results)


async def _get_pass_with_artifact_access(
    session: SessionDep, pass_id: int, current_user: User
) -> Pass:
    """404 unless the caller may access this pass's (private) capture artifacts."""
    pass_obj = await session.get(Pass, pass_id)
    if pass_obj is None or not await _can_access_artifacts(session, pass_obj, current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="pass not found")
    return pass_obj


@router.get("/{pass_id}/artifacts", response_model=list[ArtifactInfo])
async def list_pass_artifacts(
    pass_id: int, session: SessionDep, current_user: CurrentUser, settings: SettingsDep
) -> list[ArtifactInfo]:
    """List a pass's SatDump capture artifacts (requester, Admin, or featured only)."""
    await _get_pass_with_artifact_access(session, pass_id, current_user)
    return [
        ArtifactInfo.model_validate(meta)
        for meta in artifacts.list_artifacts(settings.artifact_dir, pass_id)
    ]


@router.get("/{pass_id}/artifacts/{filename}")
async def download_pass_artifact(
    pass_id: int,
    filename: str,
    session: SessionDep,
    current_user: CurrentUser,
    settings: SettingsDep,
) -> FileResponse:
    """Stream one capture artifact file back (requester, Admin, or featured only)."""
    await _get_pass_with_artifact_access(session, pass_id, current_user)
    try:
        path = artifacts.resolve_artifact(settings.artifact_dir, pass_id, filename)
    except artifacts.ArtifactError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return FileResponse(path, filename=path.name)
