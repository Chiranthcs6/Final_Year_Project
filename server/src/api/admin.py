"""Admin operations router: on-demand database backup/export (Task 8).

Uses SQLite's own online backup API to produce a transactionally-consistent
snapshot even if writes are in flight — never a raw copy of a live file. The
snapshot is written to a temp file and streamed back as a download, then removed
by a background task once the response is sent. Admin-only (rules.md §3).
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from loguru import logger
from sqlmodel import col, select
from starlette.background import BackgroundTask

from ..core.scheduling import record_system_log
from ..models import Pass, PassRequester
from ..models.enums import LogLevel, PassStatus
from ..schemas import ApprovalQueueBucket, ApprovalQueuePass
from .deps import AdminUser, SessionDep, SettingsDep

router = APIRouter(prefix="/api/admin", tags=["admin"])

_SQLITE_MARKER = ":///"


def _sqlite_path(database_url: str) -> Path | None:
    """Extract the on-disk path from a file-backed SQLite URL, else ``None``."""
    if "sqlite" not in database_url or _SQLITE_MARKER not in database_url:
        return None
    raw = database_url.split(_SQLITE_MARKER, 1)[1]
    if not raw or raw == ":memory:":
        return None
    return Path(raw).expanduser().resolve()


def _make_snapshot(source: Path, destination: Path) -> None:
    """Copy ``source`` to ``destination`` via SQLite's consistent backup API."""
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(destination))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


@router.get("/approval-queue", response_model=list[ApprovalQueueBucket])
async def approval_queue(
    session: SessionDep,
    _admin: AdminUser,
    bucket_hours: Annotated[int, Query(ge=1, le=24)] = 1,
) -> list[ApprovalQueueBucket]:
    """All PENDING_APPROVAL passes grouped into time buckets (Admin only).

    Includes the Admin's own not-yet-approved bookings alongside everyone else's,
    since no booking auto-approves anymore. Lets the Admin see, per time window,
    how many requests are competing for the single antenna before deciding what to
    approve/reject. Grouped by ``requested_aos`` into ``bucket_hours`` windows.
    """
    pending = (
        await session.exec(
            select(Pass)
            .where(col(Pass.status) == PassStatus.PENDING_APPROVAL)
            .order_by(col(Pass.requested_aos))
        )
    ).all()

    # Collect co-requesters for all pending passes in one query (avoid N+1).
    pass_ids = [p.id for p in pending if p.id is not None]
    corequesters: dict[int, list[int]] = defaultdict(list)
    if pass_ids:
        links = (
            await session.exec(
                select(PassRequester).where(col(PassRequester.pass_id).in_(pass_ids))
            )
        ).all()
        for link in links:
            corequesters[link.pass_id].append(link.user_id)

    bucket_seconds = bucket_hours * 3600
    buckets: dict[int, list[ApprovalQueuePass]] = defaultdict(list)
    for pass_obj in pending:
        if pass_obj.id is None:  # pragma: no cover - persisted rows always have ids
            continue
        key = int(pass_obj.requested_aos.replace(tzinfo=UTC).timestamp()) // bucket_seconds
        buckets[key].append(
            ApprovalQueuePass(
                pass_id=pass_obj.id,
                satellite_name=pass_obj.satellite_name,
                norad_id=pass_obj.norad_id,
                priority=pass_obj.priority,
                status=pass_obj.status,
                requested_aos=pass_obj.requested_aos.replace(tzinfo=UTC),
                requested_los=pass_obj.requested_los.replace(tzinfo=UTC),
                max_elevation_deg=pass_obj.max_elevation_deg,
                # Primary requester first, then attached co-requesters.
                requester_ids=[pass_obj.requested_by_id, *corequesters.get(pass_obj.id, [])],
            )
        )

    return [
        ApprovalQueueBucket(
            window_start=datetime.fromtimestamp(key * bucket_seconds, tz=UTC),
            window_end=datetime.fromtimestamp((key + 1) * bucket_seconds, tz=UTC),
            passes=passes,
        )
        for key, passes in sorted(buckets.items())
    ]


@router.get("/backup")
async def backup_database(
    session: SessionDep, admin: AdminUser, settings: SettingsDep
) -> FileResponse:
    """Return a consistent SQLite snapshot as a downloadable file (Admin only)."""
    source = _sqlite_path(settings.database_url)
    if source is None or not source.is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="database backup is only supported for a file-backed SQLite database",
        )

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    tmp_dir = Path(tempfile.mkdtemp(prefix="dhritvan-backup-"))
    snapshot = tmp_dir / f"dhritvan-{stamp}.db"
    _make_snapshot(source, snapshot)

    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="ADMIN",
        message="Database backup exported",
        meta={"action": "backup", "bytes": snapshot.stat().st_size},
        actor_id=admin.id,
    )
    await session.commit()

    def _cleanup() -> None:
        try:
            snapshot.unlink(missing_ok=True)
            tmp_dir.rmdir()
        except OSError as exc:  # pragma: no cover - best-effort temp cleanup
            logger.warning("Backup temp cleanup failed: {}", exc)

    return FileResponse(
        snapshot,
        media_type="application/octet-stream",
        filename=snapshot.name,
        background=BackgroundTask(_cleanup),
    )
