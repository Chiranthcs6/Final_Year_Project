"""Worker-tier configuration (rules.md §5: Type Safety & Data Validation).

All external configuration is loaded from environment variables / ``.env`` and
validated through Pydantic v2 (``pydantic-settings``). Import the process-wide
singleton via :func:`get_settings`.

Isolation (rules.md §1): this module contains NO TLE / ephemeris / observer /
orbital settings. The worker never computes orbits — it only executes the
pre-computed schedule and manages hardware.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class WorkerSettings(BaseSettings):
    """Validated configuration for the Raspberry Pi worker daemon.

    Environment variables are prefixed with ``DHRITVAN_WORKER_``
    (case-insensitive), e.g. ``DHRITVAN_WORKER_SERIAL_PORT=/dev/ttyUSB0``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DHRITVAN_WORKER_",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Identity ---
    worker_id: str = "rpi-groundstation-01"

    # --- Logging (rules.md §5) ---
    log_level: LogLevel = "INFO"
    log_dir: Path = Path("./logs")
    log_json: bool = False

    # --- Server synchronization / heartbeat (rules.md §2) ---
    server_base_url: str = "http://localhost:8000"
    sync_path: str = "/api/worker/sync"
    worker_api_key: SecretStr = SecretStr("CHANGE-ME-worker-shared-key")
    sync_interval_seconds: int = Field(default=300, ge=10)  # heartbeat cadence
    sync_timeout_seconds: float = Field(default=10.0, gt=0)

    # --- Offline autonomy cache (rules.md §2) ---
    cache_backend: Literal["sqlite", "json"] = "sqlite"
    cache_path: Path = Path("./data/worker_cache.db")

    # --- Serial rotor: YAESU G-5500 (rules.md §4) ---
    # Default to the mock driver so CI / dev boxes run without physical hardware.
    rotor_use_mock: bool = True
    serial_port: str = "/dev/ttyUSB0"
    serial_baud_rate: int = 9600
    serial_timeout_seconds: float = Field(default=2.0, gt=0)
    serial_max_retries: int = Field(default=3, ge=0)  # localized retries (CLAUDE.md)

    # Boundary limits validated before EVERY movement command (rules.md §4).
    # Elevation is hard-capped 0-180 (never command below ground). Azimuth default
    # cap is 360; raise to 450 only when using the controller's mechanical overlap.
    azimuth_min_deg: float = Field(default=0.0, ge=0.0, le=450.0)
    azimuth_max_deg: float = Field(default=360.0, ge=0.0, le=450.0)
    elevation_min_deg: float = Field(default=0.0, ge=0.0, le=180.0)
    elevation_max_deg: float = Field(default=180.0, ge=0.0, le=180.0)

    # Automated safe-state parking (rules.md §4).
    park_azimuth_deg: float = 0.0
    park_elevation_deg: float = 0.0
    idle_park_timeout_minutes: int = Field(default=60, ge=1)

    # --- SDR / SatDump (rules.md §6) ---
    sdr_use_mock: bool = True
    satdump_binary: str = "satdump"
    sdr_source: str = "rtlsdr"
    sdr_gain: float = Field(default=40.0, ge=0.0)
    sdr_sample_rate: int = Field(default=2_400_000, gt=0)
    sdr_bias: bool = False  # enable SDR bias-tee (--bias), legacy SDR_BIAS
    sdr_baseband_format: str = "ziq"  # satdump record --baseband_format
    recording_output_dir: Path = Path("./data/recordings")

    @field_validator("cache_path", "recording_output_dir", "log_dir", mode="after")
    @classmethod
    def _expand_user(cls, value: Path) -> Path:
        return value.expanduser()

    @model_validator(mode="after")
    def _validate_bounds(self) -> WorkerSettings:
        if self.azimuth_min_deg >= self.azimuth_max_deg:
            raise ValueError("azimuth_min_deg must be strictly less than azimuth_max_deg")
        if self.elevation_min_deg >= self.elevation_max_deg:
            raise ValueError("elevation_min_deg must be strictly less than elevation_max_deg")
        return self

    @property
    def sync_url(self) -> str:
        """Fully-qualified URL of the server's worker-sync endpoint."""
        return f"{self.server_base_url.rstrip('/')}/{self.sync_path.lstrip('/')}"

    @property
    def park_position(self) -> tuple[float, float]:
        """Safe home ``(azimuth_deg, elevation_deg)`` for auto-parking."""
        return (self.park_azimuth_deg, self.park_elevation_deg)


@lru_cache
def get_settings() -> WorkerSettings:
    """Return the cached, process-wide worker settings singleton."""
    return WorkerSettings()
