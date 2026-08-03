"""Async client for the server's worker-sync API (rules.md §2).

Pulls the pre-computed schedule and pushes execution history back. Network
failures are raised to the caller (the scheduler), which falls back to the local
cache — this module never silently swallows them.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from loguru import logger

from .models import ExecutionRecord, SyncPayload


class SyncClient:
    def __init__(
        self,
        *,
        sync_url: str,
        telemetry_url: str,
        api_key: str,
        timeout: float,
        artifacts_base_url: str | None = None,
    ) -> None:
        self._sync_url = sync_url
        self._telemetry_url = telemetry_url
        self._artifacts_base_url = artifacts_base_url
        self._headers = {"X-Worker-Key": api_key}
        self._timeout = timeout

    async def fetch_schedule(self) -> SyncPayload:
        """GET the schedule. Raises ``httpx.HTTPError`` on any network/HTTP error."""
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(self._sync_url, headers=self._headers)
            response.raise_for_status()
            return SyncPayload.model_validate(response.json())

    async def push_telemetry(
        self,
        *,
        worker_id: str,
        cached_pass_count: int,
        tracking: bool,
        executions: list[ExecutionRecord],
    ) -> bool:
        """Best-effort heartbeat + execution-history push. Returns ``True`` on success.

        Tolerates a server that is unreachable — records stay queued locally until
        a later attempt succeeds (offline autonomy, rules.md §2).
        """
        payload = {
            "worker_id": worker_id,
            "cached_pass_count": cached_pass_count,
            "tracking": tracking,
            "executions": [record.model_dump(mode="json") for record in executions],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    self._telemetry_url, headers=self._headers, json=payload
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.debug("Telemetry push deferred ({}): {}", type(exc).__name__, exc)
            return False
        return True

    async def upload_artifacts(self, *, pass_id: int, files: list[Path]) -> bool:
        """Best-effort upload of capture artifacts for a pass. Returns ``True`` on success.

        Tolerates an unreachable server exactly like telemetry (offline autonomy,
        rules.md §2) — the files remain on local disk for a later attempt. The
        worker never touches the server DB; it only ships bytes over HTTP.
        """
        if not files or self._artifacts_base_url is None:
            return False
        url = f"{self._artifacts_base_url.rstrip('/')}/{pass_id}/artifacts"
        try:
            multipart = [
                ("files", (path.name, await asyncio.to_thread(path.read_bytes)))
                for path in files
                if path.is_file()
            ]
            if not multipart:
                return False
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, headers=self._headers, files=multipart)
                response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            logger.debug("Artifact upload deferred ({}): {}", type(exc).__name__, exc)
            return False
        logger.bind(pass_id=pass_id, count=len(multipart)).info("Uploaded capture artifacts")
        return True
