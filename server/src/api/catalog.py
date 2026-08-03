"""Catalog + read-only dashboard endpoints (satellites, pipelines, observations,
station info)."""

from __future__ import annotations

from datetime import UTC

from fastapi import APIRouter
from sqlmodel import col, select

from ..core.featured import get_featured_norad_ids, set_featured
from ..core.pipelines import PipelineInfo, list_pipelines
from ..core.requesters import corequested_pass_ids
from ..core.satellites import SatelliteConfig, get_satellite_config, list_satellites
from ..models import Pass
from ..models.enums import PassStatus, UserRole
from ..schemas import ObservationOut, StationInfo
from .deps import AdminUser, CurrentUser, SessionDep, SettingsDep

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/satellites", response_model=list[SatelliteConfig])
async def get_satellites(
    session: SessionDep, _current_user: CurrentUser
) -> list[SatelliteConfig]:
    """Common satellites (name/frequency/pipeline metadata) for the schedule form.

    Each entry carries its Admin-curated ``is_featured`` flag (Task 6), overlaid
    from the FeaturedSatellite table so the dashboard can flag public satellites.
    """
    featured = await get_featured_norad_ids(session)
    return [
        sat.model_copy(update={"is_featured": sat.norad_id in featured})
        for sat in list_satellites()
    ]


async def _toggle_featured(
    session: SessionDep, admin: AdminUser, norad_id: int, *, featured: bool
) -> SatelliteConfig:
    await set_featured(session, norad_id=norad_id, admin=admin, featured=featured)
    base = get_satellite_config(norad_id) or SatelliteConfig(
        norad_id=norad_id, name=f"NORAD {norad_id}"
    )
    return base.model_copy(update={"is_featured": featured})


@router.post("/satellites/{norad_id}/feature", response_model=SatelliteConfig)
async def feature_satellite(
    norad_id: int, session: SessionDep, admin: AdminUser
) -> SatelliteConfig:
    """Mark a satellite featured (public passes). Admin only."""
    return await _toggle_featured(session, admin, norad_id, featured=True)


@router.post("/satellites/{norad_id}/unfeature", response_model=SatelliteConfig)
async def unfeature_satellite(
    norad_id: int, session: SessionDep, admin: AdminUser
) -> SatelliteConfig:
    """Remove a satellite's featured status. Admin only."""
    return await _toggle_featured(session, admin, norad_id, featured=False)


@router.get("/pipelines", response_model=list[PipelineInfo])
async def get_pipelines(_current_user: CurrentUser) -> list[PipelineInfo]:
    """Common SatDump pipelines; users may also enter a custom pipeline id."""
    return list_pipelines()


@router.get("/observations", response_model=list[ObservationOut])
async def get_observations(session: SessionDep, current_user: CurrentUser) -> list[ObservationOut]:
    """Executed pass history (COMPLETED / FAILED) — private by default (model v2).

    A regular user sees only their OWN completed passes, any they co-requested,
    and any on a *featured* satellite (public history, e.g. the ISS). Admins see
    everything. This is where the owner/featured filter lives — the upcoming
    schedule (``GET /api/passes``) is fully public.
    """
    statement = select(Pass).where(
        col(Pass.status).in_([PassStatus.COMPLETED, PassStatus.FAILED])
    )
    if current_user.role is not UserRole.ADMIN:
        featured = await get_featured_norad_ids(session)
        cofrequested = await corequested_pass_ids(session, current_user.id)
        visible = col(Pass.requested_by_id) == current_user.id
        if featured:
            visible = visible | col(Pass.norad_id).in_(featured)
        if cofrequested:
            visible = visible | col(Pass.id).in_(cofrequested)
        statement = statement.where(visible)
    statement = statement.order_by(col(Pass.los).desc())
    passes = (await session.exec(statement)).all()
    return [
        ObservationOut(
            id=pass_obj.id,
            satellite_name=pass_obj.satellite_name,
            norad_id=pass_obj.norad_id,
            aos=pass_obj.aos.replace(tzinfo=UTC),
            los=pass_obj.los.replace(tzinfo=UTC),
            status=pass_obj.status,
            outcome="GOOD" if pass_obj.status is PassStatus.COMPLETED else "FAILED",
            max_elevation_deg=pass_obj.max_elevation_deg,
            resolution_note=pass_obj.resolution_note,
        )
        for pass_obj in passes
        if pass_obj.id is not None
    ]


@router.get("/station", response_model=StationInfo)
async def get_station(settings: SettingsDep, _current_user: CurrentUser) -> StationInfo:
    """Ground-station configuration for the Station Info page."""
    return StationInfo(
        app_name=settings.app_name,
        environment=settings.environment,
        latitude=settings.station_latitude,
        longitude=settings.station_longitude,
        elevation_m=settings.station_elevation_m,
        guard_band_seconds=settings.guard_band_seconds,
        sync_horizon_hours=settings.sync_horizon_hours,
        worker_offline_after_seconds=settings.worker_offline_after_seconds,
    )
