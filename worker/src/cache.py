"""Offline autonomy cache (rules.md §2).

Persists the server-provided schedule to a local SQLite database the moment it
arrives, so the worker keeps tracking through a server/network outage. Also
stores execution history to be pushed back once connectivity returns.

Isolation (rules.md §1): this is the worker's OWN local store — it never touches
the central server database.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
from loguru import logger

from .models import ExecutionRecord, ScheduledPass, SyncPayload, TLEBlock, TrackPoint

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduled_passes (
    pass_id           INTEGER PRIMARY KEY,
    satellite_name    TEXT NOT NULL,
    norad_id          INTEGER NOT NULL,
    aos               TEXT NOT NULL,
    los               TEXT NOT NULL,
    max_elevation_deg REAL,
    frequency_hz      INTEGER,
    pipeline          TEXT,
    tle_name          TEXT NOT NULL,
    tle_line1         TEXT NOT NULL,
    tle_line2         TEXT NOT NULL,
    track_points      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pass_id     INTEGER NOT NULL,
    norad_id    INTEGER NOT NULL,
    status      TEXT NOT NULL,
    detail      TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    synced      INTEGER NOT NULL DEFAULT 0
);
"""


class ScheduleCache:
    """Async SQLite-backed store for the worker's schedule and execution log."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_SCHEMA)
        await self._db.commit()
        logger.bind(path=str(self._path)).info("Offline cache ready")

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def _conn(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("cache is not connected")
        return self._db

    async def save_schedule(self, payload: SyncPayload) -> None:
        """Replace the cached schedule atomically with a fresh payload."""
        conn = self._conn
        await conn.execute("DELETE FROM scheduled_passes")
        await conn.executemany(
            """INSERT INTO scheduled_passes (
                   pass_id, satellite_name, norad_id, aos, los, max_elevation_deg,
                   frequency_hz, pipeline, tle_name, tle_line1, tle_line2, track_points)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    p.pass_id,
                    p.satellite_name,
                    p.norad_id,
                    p.aos.isoformat(),
                    p.los.isoformat(),
                    p.max_elevation_deg,
                    p.frequency_hz,
                    p.pipeline,
                    p.tle.name,
                    p.tle.line1,
                    p.tle.line2,
                    json.dumps([tp.model_dump() for tp in p.track_points]),
                )
                for p in payload.passes
            ],
        )
        await self._set_meta("last_sync_at", datetime.now(UTC).isoformat())
        await self._set_meta("guard_band_seconds", str(payload.guard_band_seconds))
        await conn.commit()
        logger.bind(count=len(payload.passes)).info("Schedule persisted to offline cache")

    def _row_to_pass(self, row: aiosqlite.Row) -> ScheduledPass:
        points = [TrackPoint.model_validate(tp) for tp in json.loads(row["track_points"])]
        return ScheduledPass(
            pass_id=row["pass_id"],
            satellite_name=row["satellite_name"],
            norad_id=row["norad_id"],
            aos=datetime.fromisoformat(row["aos"]),
            los=datetime.fromisoformat(row["los"]),
            max_elevation_deg=row["max_elevation_deg"],
            frequency_hz=row["frequency_hz"],
            pipeline=row["pipeline"],
            tle=TLEBlock(name=row["tle_name"], line1=row["tle_line1"], line2=row["tle_line2"]),
            track_points=points,
        )

    async def get_upcoming_passes(self, now: datetime) -> list[ScheduledPass]:
        """Return cached passes whose LOS is still in the future, ordered by AOS."""
        async with self._conn.execute(
            "SELECT * FROM scheduled_passes WHERE los > ? ORDER BY aos", (now.isoformat(),)
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_pass(row) for row in rows]

    async def get_pass(self, pass_id: int) -> ScheduledPass | None:
        async with self._conn.execute(
            "SELECT * FROM scheduled_passes WHERE pass_id = ?", (pass_id,)
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_pass(row) if row is not None else None

    async def record_execution(self, record: ExecutionRecord) -> None:
        await self._conn.execute(
            """INSERT INTO execution_log (pass_id, norad_id, status, detail, recorded_at)
               VALUES (?,?,?,?,?)""",
            (
                record.pass_id,
                record.norad_id,
                record.status,
                record.detail,
                record.recorded_at.isoformat(),
            ),
        )
        await self._conn.commit()

    async def unsynced_executions(self) -> list[tuple[int, ExecutionRecord]]:
        async with self._conn.execute(
            "SELECT * FROM execution_log WHERE synced = 0 ORDER BY id"
        ) as cursor:
            rows = await cursor.fetchall()
        return [
            (
                row["id"],
                ExecutionRecord(
                    pass_id=row["pass_id"],
                    norad_id=row["norad_id"],
                    status=row["status"],
                    detail=row["detail"],
                    recorded_at=datetime.fromisoformat(row["recorded_at"]),
                ),
            )
            for row in rows
        ]

    async def mark_synced(self, execution_ids: list[int]) -> None:
        if not execution_ids:
            return
        await self._conn.executemany(
            "UPDATE execution_log SET synced = 1 WHERE id = ?",
            [(execution_id,) for execution_id in execution_ids],
        )
        await self._conn.commit()

    async def last_sync_at(self) -> datetime | None:
        value = await self._get_meta("last_sync_at")
        return datetime.fromisoformat(value) if value else None

    async def _set_meta(self, key: str, value: str) -> None:
        await self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def _get_meta(self, key: str) -> str | None:
        async with self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
        return str(row["value"]) if row is not None else None
