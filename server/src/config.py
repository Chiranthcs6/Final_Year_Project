"""Server-tier configuration (rules.md §5: Type Safety & Data Validation).

All external configuration is loaded from environment variables / ``.env`` and
validated through Pydantic v2 (``pydantic-settings``). Import the process-wide
singleton via :func:`get_settings`.

Isolation (rules.md §1): this module contains NO hardware/serial/SDR settings —
those belong exclusively to the worker tier (``worker/src/config.py``).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

# Repo root (…/server/src/config.py -> parents[2]); default location for the
# generated initial-admin credentials file.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ServerSettings(BaseSettings):
    """Validated configuration for the FastAPI server.

    Environment variables are prefixed with ``DHRITVAN_`` (case-insensitive),
    e.g. ``DHRITVAN_STATION_LATITUDE=42.3396``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DHRITVAN_",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---
    app_name: str = "Dhritvan Ground Station Server"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    api_host: str = "0.0.0.0"  # bind-all is intentional for the containerized API service
    api_port: int = Field(default=8000, ge=1, le=65535)

    # --- Logging (rules.md §5) ---
    log_level: LogLevel = "INFO"
    log_dir: Path = Path("./logs")
    log_json: bool = False  # emit JSON lines for aggregation in production

    # --- Database ---
    database_url: str = "sqlite+aiosqlite:///./data/dhritvan.db"

    # --- Security / JWT (RBAC — rules.md §3) ---
    jwt_secret: SecretStr = SecretStr("CHANGE-ME-dev-only-insecure-secret")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=60, ge=1)

    # Initial Admin (Owner) seeded on first startup if the user table is empty.
    # If no password is configured, a strong random one is generated, written to
    # `admin_login_file`, and the account is flagged to force a password change.
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: SecretStr | None = None
    admin_login_file: Path = _PROJECT_ROOT / "admin.login"

    # --- Worker Sync API ---
    # Shared key the worker presents on GET /api/worker/sync.
    worker_api_key: SecretStr = SecretStr("CHANGE-ME-worker-shared-key")
    # Horizon of the flat schedule served to the worker (Master Directive 2.3).
    sync_horizon_hours: int = Field(default=72, ge=1)
    # Mandatory hardware guard band between consecutive passes (rules.md §4 /
    # skills.md); the rotor needs time to reset before the next AOS.
    guard_band_seconds: int = Field(default=60, ge=0)
    # A worker is considered offline if no telemetry heartbeat arrives within this.
    worker_offline_after_seconds: int = Field(default=900, ge=30)

    # Directory where the worker's uploaded SatDump capture artifacts are stored,
    # laid out per-pass ({artifact_dir}/{pass_id}/<file>). Served back to the
    # owning user / Admins over the pass artifact endpoints.
    artifact_dir: Path = Path("./data/artifacts")
    # Reject uploaded artifacts larger than this (bytes) to bound disk usage.
    artifact_max_bytes: int = Field(default=512 * 1024 * 1024, ge=1)

    # --- Login brute-force protection (rules.md §3) ---
    # After this many consecutive failures for one username within the window,
    # that account is locked out for `login_lockout_seconds`.
    login_max_failed_attempts: int = Field(default=5, ge=1)
    login_failure_window_seconds: int = Field(default=300, ge=1)
    login_lockout_seconds: int = Field(default=60, ge=1)

    # --- Skyfield / TLE (orbital prediction lives ONLY on the server) ---
    # TLEs are pulled per-satellite from Celestrak's GP API (by NORAD id).
    tle_cache_dir: Path = Path("./data/tle")
    tle_source_url: str = "https://celestrak.org/NORAD/elements/gp.php"
    tle_max_age_hours: float = Field(default=6.0, gt=0)
    ephemeris_file: str = "de421.bsp"

    # --- CORS (for the SvelteKit dashboard during development) ---
    cors_allow_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:4173",
        "http://localhost:3000",
    ]

    # --- Ground-station coordinates (WGS-84, observer for Skyfield) ---
    station_latitude: float = Field(default=0.0, ge=-90.0, le=90.0)
    station_longitude: float = Field(default=0.0, ge=-180.0, le=180.0)
    station_elevation_m: float = Field(default=0.0, ge=-500.0, le=9000.0)

    @field_validator("log_dir", "tle_cache_dir", "artifact_dir", mode="after")
    @classmethod
    def _expand_user(cls, value: Path) -> Path:
        return value.expanduser()

    @property
    def station_coordinates(self) -> tuple[float, float, float]:
        """Return ``(latitude, longitude, elevation_m)`` for the observer."""
        return (self.station_latitude, self.station_longitude, self.station_elevation_m)


@lru_cache
def get_settings() -> ServerSettings:
    """Return the cached, process-wide server settings singleton."""
    return ServerSettings()
