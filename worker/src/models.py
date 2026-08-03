"""Worker-local Pydantic models for the server sync payload (rules.md §5).

These MIRROR the server's ``WorkerSyncResponse`` wire contract but are defined
independently — the worker never imports server code (rules.md §1 isolation).
Incoming JSON is validated here before it is trusted or cached.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class TrackPoint(BaseModel):
    t: float  # unix-epoch seconds (UTC)
    az: float
    el: float


class TLEBlock(BaseModel):
    name: str
    line1: str
    line2: str


class ScheduledPass(BaseModel):
    pass_id: int
    satellite_name: str
    norad_id: int
    aos: datetime
    los: datetime
    max_elevation_deg: float | None = None
    frequency_hz: int | None = None
    pipeline: str | None = None
    tle: TLEBlock
    track_points: list[TrackPoint] = []


class SyncPayload(BaseModel):
    generated_at: datetime
    horizon_hours: int
    guard_band_seconds: int
    count: int
    passes: list[ScheduledPass] = []


class ExecutionRecord(BaseModel):
    """Local execution-history entry, pushed back to the server when online."""

    pass_id: int
    norad_id: int
    status: str  # COMPLETED | FAILED | SKIPPED
    detail: str
    recorded_at: datetime
