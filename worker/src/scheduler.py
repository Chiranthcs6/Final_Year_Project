"""Async task scheduler (rules.md §5 — replaces any ``time.sleep`` loop).

Uses APScheduler's ``AsyncIOScheduler`` to run:
  * a recurring **sync** job (pull schedule → persist to cache → (re)schedule
    tracking jobs). On network failure it logs and keeps going from the cache —
    the offline-autonomy fallback (rules.md §2).
  * one **tracking** job per upcoming pass, fired at its AOS.
  * an **idle watchdog** that parks the rotor after a configurable idle period
    with no passes (rules.md §4).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from .cache import ScheduleCache
from .client import SyncClient
from .config import WorkerSettings
from .hardware.base import HardwareError, RotorDriver
from .tracker import PassTracker

_IDLE_CHECK_INTERVAL_SECONDS = 60
_MISFIRE_GRACE_SECONDS = 30


class WorkerScheduler:
    def __init__(
        self,
        *,
        cache: ScheduleCache,
        client: SyncClient,
        tracker: PassTracker,
        rotor: RotorDriver,
        settings: WorkerSettings,
    ) -> None:
        self._cache = cache
        self._client = client
        self._tracker = tracker
        self._rotor = rotor
        self._settings = settings
        self._scheduler = AsyncIOScheduler()
        self._tracking = False
        self._last_activity = datetime.now(UTC)

    def start(self) -> None:
        self._scheduler.add_job(
            self._sync_job,
            IntervalTrigger(seconds=self._settings.sync_interval_seconds),
            id="sync",
            replace_existing=True,
            next_run_time=datetime.now(UTC),  # run once immediately
        )
        self._scheduler.add_job(
            self._idle_watchdog,
            IntervalTrigger(seconds=_IDLE_CHECK_INTERVAL_SECONDS),
            id="idle-watchdog",
            replace_existing=True,
        )
        self._scheduler.start()
        logger.info(
            "Worker scheduler started (sync every {}s)", self._settings.sync_interval_seconds
        )

    async def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        logger.info("Worker scheduler stopped")

    async def sync_once(self) -> None:
        """Pull + persist the schedule, then (re)schedule tracking jobs.

        On a network error, falls back transparently to the cached schedule.
        """
        try:
            payload = await self._client.fetch_schedule()
            await self._cache.save_schedule(payload)
            logger.bind(count=payload.count).info("Synced schedule from server")
        except httpx.HTTPError as exc:
            logger.warning(
                "Server unreachable ({}); continuing from local cache (offline autonomy)", exc
            )
        await self._send_telemetry()
        await self._schedule_tracking_jobs()

    async def _sync_job(self) -> None:
        await self.sync_once()

    async def _send_telemetry(self) -> None:
        """Heartbeat + best-effort execution-history push (marks synced on success)."""
        pending = await self._cache.unsynced_executions()
        records = [record for _, record in pending]
        cached = len(await self._cache.get_upcoming_passes(datetime.now(UTC)))
        pushed = await self._client.push_telemetry(
            worker_id=self._settings.worker_id,
            cached_pass_count=cached,
            tracking=self._tracking,
            executions=records,
        )
        if pushed and pending:
            await self._cache.mark_synced([execution_id for execution_id, _ in pending])
            logger.bind(count=len(records)).info("Pushed execution history to server")

    async def _schedule_tracking_jobs(self) -> None:
        now = datetime.now(UTC)
        passes = await self._cache.get_upcoming_passes(now)
        for pass_ in passes:
            run_time = pass_.aos if pass_.aos > now else now + timedelta(seconds=1)
            self._scheduler.add_job(
                self._run_pass,
                DateTrigger(run_date=run_time),
                args=[pass_.pass_id],
                id=f"pass-{pass_.pass_id}",
                replace_existing=True,
                misfire_grace_time=_MISFIRE_GRACE_SECONDS,
            )
        logger.bind(count=len(passes)).debug("Tracking jobs (re)scheduled")

    async def _run_pass(self, pass_id: int) -> None:
        pass_ = await self._cache.get_pass(pass_id)
        if pass_ is None:  # pragma: no cover - cache churn safety net
            logger.bind(pass_id=pass_id).warning("Pass no longer in cache; skipping")
            return
        self._tracking = True
        self._last_activity = datetime.now(UTC)
        try:
            record = await self._tracker.track_pass(pass_)
            await self._cache.record_execution(record)
            await self._upload_artifacts(pass_.pass_id, pass_.norad_id)
        finally:
            self._tracking = False
            self._last_activity = datetime.now(UTC)

    async def _upload_artifacts(self, pass_id: int, norad_id: int) -> None:
        """Best-effort push of this pass's capture files to the server (rules.md §2).

        Capture files are named ``{norad_id}_{pass_id}*`` by the SDR driver. A
        failed upload is non-fatal — the files stay on disk for a later sync.
        """
        output_dir = self._settings.recording_output_dir
        if not output_dir.is_dir():
            return
        files = sorted(output_dir.glob(f"{norad_id}_{pass_id}*"))
        if files:
            await self._client.upload_artifacts(pass_id=pass_id, files=files)

    async def _idle_watchdog(self) -> None:
        if self._tracking:
            return
        idle_seconds = (datetime.now(UTC) - self._last_activity).total_seconds()
        if idle_seconds >= self._settings.idle_park_timeout_minutes * 60:
            logger.bind(idle_seconds=int(idle_seconds)).info(
                "Idle timeout exceeded; parking rotor to safe state"
            )
            try:
                await self._rotor.park()
            except HardwareError as exc:
                logger.error("Idle park failed: {}", exc)
            self._last_activity = datetime.now(UTC)  # reset to avoid repeated parking
