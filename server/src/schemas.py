"""Pydantic v2 request/response DTOs — the validated API boundary (rules.md §5).

Kept separate from the SQLModel tables so the wire contract can evolve
independently of storage and never leaks internal columns (e.g. hashed
passwords).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import security
from .models.enums import PassPriority, PassStatus, UserRole

# --------------------------------------------------------------------------- #
# Auth / users
# --------------------------------------------------------------------------- #


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


def _validate_strength(password: str) -> str:
    """Reusable Pydantic validator: enforce the shared password strength policy."""
    security.validate_password_strength(password)
    return password


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: UserRole = UserRole.REGULAR

    _check_password = field_validator("password")(_validate_strength)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: UserRole
    is_active: bool
    must_change_password: bool
    created_at: datetime


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)

    _check_password = field_validator("new_password")(_validate_strength)


class ForgotPasswordRequest(BaseModel):
    """Self-service reset request. Never reveals whether the username exists."""

    username: str = Field(min_length=1, max_length=64)


class MessageResponse(BaseModel):
    """Generic, non-revealing acknowledgement."""

    detail: str


# --------------------------------------------------------------------------- #
# Passes
# --------------------------------------------------------------------------- #


class TLEBlock(BaseModel):
    """Raw two-line element set."""

    name: str
    line1: str
    line2: str


class PassBookingRequest(BaseModel):
    """Request to book/track a satellite pass.

    If ``requested_aos``/``requested_los`` (and optionally ``tle``) are omitted,
    the server predicts the next pass over the station for ``norad_id`` using
    Skyfield. Supplying them explicitly enables fully offline booking + testing.
    """

    norad_id: int
    satellite_name: str | None = None
    frequency_hz: int | None = None
    pipeline: str | None = None
    requested_aos: datetime | None = None
    requested_los: datetime | None = None
    tle: TLEBlock | None = None


class PassRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    satellite_name: str
    norad_id: int
    frequency_hz: int | None
    pipeline: str | None
    requested_aos: datetime
    requested_los: datetime
    aos: datetime
    los: datetime
    max_elevation_deg: float | None
    status: PassStatus
    priority: PassPriority
    resolution_note: str | None
    requested_by_id: int
    approved_by_id: int | None
    created_at: datetime
    updated_at: datetime


class PassPreviewRequest(BaseModel):
    """A proposed booking window to test for conflicts (read-only, creates nothing)."""

    requested_aos: datetime
    requested_los: datetime
    norad_id: int | None = None


class PassConflictInfo(BaseModel):
    """A single existing pass the proposed window would contend with."""

    pass_id: int
    satellite_name: str
    priority: PassPriority
    aos: datetime
    los: datetime


class PassPreviewResponse(BaseModel):
    """Read-only conflict-resolution result for a proposed window."""

    outcome: str  # KEPT | TRUNCATED | PREEMPTED
    would_conflict: bool
    requested_aos: datetime
    requested_los: datetime
    effective_aos: datetime | None
    effective_los: datetime | None
    reason: str
    conflicts: list[PassConflictInfo]


class BulkPassRequest(BaseModel):
    """A batch of pass ids for a bulk admin action."""

    pass_ids: list[int] = Field(min_length=1)


class BulkPassResult(BaseModel):
    """Per-id outcome of a bulk action (the batch never fails as a whole)."""

    pass_id: int
    ok: bool
    status: PassStatus | None = None
    error: str | None = None


class BulkPassResponse(BaseModel):
    succeeded: int
    failed: int
    results: list[BulkPassResult]


class ArtifactInfo(BaseModel):
    """One downloadable capture artifact stored for a pass."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    size_bytes: int
    modified_at: datetime


class ApprovalQueuePass(BaseModel):
    """A single PENDING_APPROVAL pass as shown in the Admin approval queue."""

    pass_id: int
    satellite_name: str
    norad_id: int
    priority: PassPriority
    status: PassStatus
    requested_aos: datetime
    requested_los: datetime
    max_elevation_deg: float | None
    requester_ids: list[int]  # primary requester first, then attached co-requesters


class ApprovalQueueBucket(BaseModel):
    """PENDING_APPROVAL passes grouped into a time window competing for the antenna."""

    window_start: datetime
    window_end: datetime
    passes: list[ApprovalQueuePass]


# --------------------------------------------------------------------------- #
# Worker sync (GET /api/worker/sync) — flat, lightweight schedule
# --------------------------------------------------------------------------- #


class TrackPoint(BaseModel):
    t: float  # unix-epoch seconds (UTC)
    az: float  # azimuth degrees
    el: float  # elevation degrees


class WorkerSyncPass(BaseModel):
    pass_id: int
    satellite_name: str
    norad_id: int
    aos: datetime
    los: datetime
    max_elevation_deg: float | None
    frequency_hz: int | None
    pipeline: str | None
    tle: TLEBlock
    track_points: list[TrackPoint]


class WorkerSyncResponse(BaseModel):
    generated_at: datetime
    horizon_hours: int
    guard_band_seconds: int
    count: int
    passes: list[WorkerSyncPass]


# --------------------------------------------------------------------------- #
# Worker telemetry / status (execution history push-back + heartbeat)
# --------------------------------------------------------------------------- #


class ExecutionRecordIn(BaseModel):
    pass_id: int
    norad_id: int
    status: str  # COMPLETED | FAILED | SKIPPED
    detail: str
    recorded_at: datetime


class WorkerTelemetryIn(BaseModel):
    worker_id: str
    cached_pass_count: int = 0
    tracking: bool = False
    executions: list[ExecutionRecordIn] = []


class WorkerStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    worker_id: str
    last_seen: datetime
    online: bool
    cached_pass_count: int
    tracking: bool


# --------------------------------------------------------------------------- #
# Live tracking map (ground track), observations, station info
# --------------------------------------------------------------------------- #


class GeoPoint(BaseModel):
    t: float  # unix-epoch seconds (UTC)
    lat: float
    lon: float
    alt_km: float


class GroundTrackResponse(BaseModel):
    norad_id: int
    generated_at: datetime
    station_lat: float
    station_lon: float
    current: GeoPoint | None
    points: list[GeoPoint]


class ObservationOut(BaseModel):
    id: int
    satellite_name: str
    norad_id: int
    aos: datetime
    los: datetime
    status: PassStatus
    outcome: str  # GOOD | FAILED
    max_elevation_deg: float | None
    resolution_note: str | None


class StationInfo(BaseModel):
    app_name: str
    environment: str
    latitude: float
    longitude: float
    elevation_m: float
    guard_band_seconds: int
    sync_horizon_hours: int
    worker_offline_after_seconds: int
