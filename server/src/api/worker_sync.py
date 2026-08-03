"""Worker synchronization endpoint (Master Directive 2.3).

``GET /api/worker/sync`` returns an optimized, flat JSON schedule of **APPROVED**
passes for the next ``sync_horizon_hours`` (default 72h): timestamps,
az/el track vectors, target frequency, SatDump pipeline, and the raw TLE block.
Only APPROVED passes are ever served — PENDING/PREEMPTED/REJECTED are excluded
(rules.md §3). Authenticated via the shared worker key (``X-Worker-Key``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlmodel import col, select

from .. import artifacts
from ..core.scheduling import record_system_log
from ..models import Pass, SystemLog, WorkerStatus
from ..models.enums import LogLevel, PassStatus
from ..schemas import (
    ArtifactInfo,
    TLEBlock,
    TrackPoint,
    WorkerStatusOut,
    WorkerSyncPass,
    WorkerSyncResponse,
    WorkerTelemetryIn,
)
from .deps import CurrentUser, SessionDep, SettingsDep, verify_worker_key

router = APIRouter(prefix="/api/worker", tags=["worker"])


@router.get("/sync", response_model=WorkerSyncResponse, dependencies=[Depends(verify_worker_key)])
async def worker_sync(session: SessionDep, settings: SettingsDep) -> WorkerSyncResponse:
    now = datetime.now(UTC).replace(tzinfo=None)
    horizon_end = now + timedelta(hours=settings.sync_horizon_hours)

    statement = (
        select(Pass)
        .where(
            col(Pass.status) == PassStatus.APPROVED,
            col(Pass.los) > now,
            col(Pass.aos) < horizon_end,
        )
        .order_by(col(Pass.aos))
    )
    passes = (await session.exec(statement)).all()

    items: list[WorkerSyncPass] = []
    for pass_obj in passes:
        if pass_obj.id is None:  # pragma: no cover - persisted rows always have ids
            continue
        aos_utc = pass_obj.aos.replace(tzinfo=UTC)
        los_utc = pass_obj.los.replace(tzinfo=UTC)
        aos_epoch, los_epoch = aos_utc.timestamp(), los_utc.timestamp()

        # Serve only the pointing vectors inside the (possibly truncated) window.
        track = [
            TrackPoint(t=point["t"], az=point["az"], el=point["el"])
            for point in pass_obj.track_points
            if aos_epoch <= point["t"] <= los_epoch
        ]

        items.append(
            WorkerSyncPass(
                pass_id=pass_obj.id,
                satellite_name=pass_obj.satellite_name,
                norad_id=pass_obj.norad_id,
                aos=aos_utc,
                los=los_utc,
                max_elevation_deg=pass_obj.max_elevation_deg,
                frequency_hz=pass_obj.frequency_hz,
                pipeline=pass_obj.pipeline,
                tle=TLEBlock(
                    name=pass_obj.tle_name,
                    line1=pass_obj.tle_line1,
                    line2=pass_obj.tle_line2,
                ),
                track_points=track,
            )
        )

    return WorkerSyncResponse(
        generated_at=datetime.now(UTC),
        horizon_hours=settings.sync_horizon_hours,
        guard_band_seconds=settings.guard_band_seconds,
        count=len(items),
        passes=items,
    )


@router.post("/telemetry", dependencies=[Depends(verify_worker_key)])
async def worker_telemetry(payload: WorkerTelemetryIn, session: SessionDep) -> dict[str, bool]:
    """Receive a worker heartbeat + execution history (worker-key authenticated)."""
    now = datetime.now(UTC).replace(tzinfo=None)
    status = await session.get(WorkerStatus, payload.worker_id)
    if status is None:
        status = WorkerStatus(worker_id=payload.worker_id)
        session.add(status)
    status.last_seen = now
    status.cached_pass_count = payload.cached_pass_count
    status.tracking = payload.tracking
    # Fresh heartbeat -> worker is online; arm the next offline transition alert.
    status.alerted_offline = False

    for record in payload.executions:
        session.add(
            SystemLog(
                level=LogLevel.INFO if record.status == "COMPLETED" else LogLevel.WARNING,
                category="WORKER_EXEC",
                message=f"Pass {record.pass_id} {record.status}: {record.detail}",
                meta={
                    "pass_id": record.pass_id,
                    "norad_id": record.norad_id,
                    "worker_id": payload.worker_id,
                    "status": record.status,
                },
            )
        )
        # Reflect the execution outcome on the pass so it appears in observations.
        pass_obj = await session.get(Pass, record.pass_id)
        if pass_obj is not None and pass_obj.status is PassStatus.APPROVED:
            if record.status == "COMPLETED":
                pass_obj.status = PassStatus.COMPLETED
            elif record.status == "FAILED":
                pass_obj.status = PassStatus.FAILED
            pass_obj.resolution_note = record.detail
            pass_obj.updated_at = now
    await session.commit()
    return {"ok": True}


@router.post(
    "/passes/{pass_id}/artifacts",
    response_model=list[ArtifactInfo],
    dependencies=[Depends(verify_worker_key)],
)
async def upload_pass_artifacts(
    pass_id: int,
    session: SessionDep,
    settings: SettingsDep,
    files: Annotated[list[UploadFile], File()],
) -> list[ArtifactInfo]:
    """Receive SatDump capture files for a completed pass (worker-key authenticated).

    The worker owns the hardware/capture; the server only persists the bytes so
    the owning user / Admins can download them later (rules.md §1 tier isolation).
    """
    pass_obj = await session.get(Pass, pass_id)
    if pass_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="pass not found")

    for upload in files:
        data = await upload.read()
        if len(data) > settings.artifact_max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"artifact '{upload.filename}' exceeds the size limit",
            )
        try:
            artifacts.store_artifact(
                settings.artifact_dir, pass_id, upload.filename or "capture.bin", data
            )
        except artifacts.ArtifactError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc

    return [
        ArtifactInfo.model_validate(meta)
        for meta in artifacts.list_artifacts(settings.artifact_dir, pass_id)
    ]


@router.get("/status", response_model=list[WorkerStatusOut])
async def worker_status(
    session: SessionDep, settings: SettingsDep, _current_user: CurrentUser
) -> list[WorkerStatusOut]:
    """List known workers with an online/offline flag (dashboard-facing).

    Also detects online->offline transitions server-side and records each one as a
    SystemLog WARNING exactly once per offline episode (Task 5).
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = (await session.exec(select(WorkerStatus).order_by(col(WorkerStatus.worker_id)))).all()

    out: list[WorkerStatusOut] = []
    changed = False
    for row in rows:
        online = (now - row.last_seen).total_seconds() < settings.worker_offline_after_seconds
        if not online and not row.alerted_offline:
            await record_system_log(
                session,
                level=LogLevel.WARNING,
                category="WORKER_OFFLINE",
                message=f"Worker '{row.worker_id}' went offline (last seen {row.last_seen}Z)",
                meta={"worker_id": row.worker_id, "last_seen": row.last_seen.isoformat()},
            )
            row.alerted_offline = True
            changed = True
        elif online and row.alerted_offline:
            row.alerted_offline = False
            changed = True
        out.append(
            WorkerStatusOut(
                worker_id=row.worker_id,
                last_seen=row.last_seen.replace(tzinfo=UTC),
                online=online,
                cached_pass_count=row.cached_pass_count,
                tracking=row.tracking,
            )
        )
    if changed:
        await session.commit()
    return out
