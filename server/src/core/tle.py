"""TLE acquisition (refactor of legacy ``tle_reader.py``).

Fetches two-line element sets per-satellite from Celestrak's GP API (by NORAD
id) over async HTTP (``httpx``) and caches them on disk. On a network failure a
stale cached TLE is returned when available (best-effort resilience) rather than
aborting a prediction. Users may also supply a custom TLE per booking, bypassing
this fetch entirely.

This module lives ONLY on the server: the worker never fetches or parses TLEs;
it receives raw TLE blocks pre-computed in the sync payload (rules.md §1).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import httpx
from loguru import logger
from pydantic import BaseModel

from ..config import ServerSettings, get_settings


class TLEFetchError(RuntimeError):
    """Raised when a TLE can be neither fetched nor served from cache."""


class TLE(BaseModel):
    name: str
    line1: str
    line2: str
    fetched_at: datetime


def _cache_file(settings: ServerSettings, norad_id: int) -> Path:
    return settings.tle_cache_dir / f"{norad_id}.json"


def _age_hours(fetched_at: datetime) -> float:
    return (datetime.now(UTC) - fetched_at).total_seconds() / 3600.0


def _read_cache(path: Path) -> TLE | None:
    if not path.is_file():
        return None
    try:
        return TLE.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Failed to read TLE cache {}: {}", path, exc)
        return None


def _write_cache(path: Path, tle: TLE) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(tle.model_dump_json(), encoding="utf-8")
    except OSError as exc:
        logger.warning("Failed to write TLE cache {}: {}", path, exc)


def _parse_celestrak_tle(text: str, norad_id: int) -> TLE:
    """Parse Celestrak's 3-line GP/TLE response (raises on invalid input)."""
    lines = [line.rstrip() for line in text.strip().splitlines() if line.strip()]
    if len(lines) < 3 or not lines[1].startswith("1 ") or not lines[2].startswith("2 "):
        # Celestrak returns "No GP data found" (HTTP 200) for unknown ids.
        raise TLEFetchError(
            f"Celestrak returned no valid TLE for NORAD {norad_id}: {text.strip()[:80]!r}"
        )
    return TLE(
        name=lines[0].strip(),
        line1=lines[1].strip(),
        line2=lines[2].strip(),
        fetched_at=datetime.now(UTC),
    )


async def fetch_tle(
    norad_id: int,
    *,
    settings: ServerSettings | None = None,
    client: httpx.AsyncClient | None = None,
) -> TLE:
    """Fetch a fresh TLE from Celestrak. Raises :class:`TLEFetchError` on failure."""
    settings = settings or get_settings()
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=15.0)
    try:
        response = await client.get(
            settings.tle_source_url, params={"CATNR": norad_id, "FORMAT": "TLE"}
        )
        response.raise_for_status()
        text = response.text
    except httpx.HTTPError as exc:
        raise TLEFetchError(f"Celestrak TLE fetch failed for {norad_id}: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    tle = _parse_celestrak_tle(text, norad_id)
    logger.bind(norad_id=norad_id).info("Fetched fresh TLE for {}", tle.name)
    return tle


async def get_tle(
    norad_id: int,
    *,
    settings: ServerSettings | None = None,
    client: httpx.AsyncClient | None = None,
) -> TLE:
    """Return a TLE, preferring a fresh cache entry, then a live fetch, then a
    stale cache entry as a last resort."""
    settings = settings or get_settings()
    path = _cache_file(settings, norad_id)

    cached = await asyncio.to_thread(_read_cache, path)
    if cached is not None and _age_hours(cached.fetched_at) <= settings.tle_max_age_hours:
        logger.bind(norad_id=norad_id).debug("Using cached TLE for {}", cached.name)
        return cached

    try:
        fresh = await fetch_tle(norad_id, settings=settings, client=client)
    except TLEFetchError:
        if cached is not None:
            logger.bind(norad_id=norad_id).warning(
                "TLE fetch failed; falling back to stale cache ({:.1f}h old)",
                _age_hours(cached.fetched_at),
            )
            return cached
        raise

    await asyncio.to_thread(_write_cache, path, fresh)
    return fresh
