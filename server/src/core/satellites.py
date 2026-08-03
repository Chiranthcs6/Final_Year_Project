"""Data-driven satellite catalog (refactor of legacy ``satellite_config.py``).

Loads a bundled ``data/satellites.json`` of common satellites and their
downlink/pipeline metadata. TLEs themselves are pulled live from Celestrak (see
:mod:`.tle`); this catalog only supplies frequency/pipeline/mode metadata used
to configure the SDR capture. Unknown satellites fall back to a generic baseband
config, and a booking may override any field (or supply a fully custom TLE).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

DEFAULT_MIN_ELEVATION_DEG = 10.0
_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "satellites.json"


class SatelliteConfig(BaseModel):
    """Per-satellite operational parameters (catalog entry / resolved config)."""

    norad_id: int
    name: str
    frequency_hz: int | None = None
    pipeline: str | None = None
    mode: str | None = None
    modulation: str | None = None
    bandwidth_hz: int | None = None
    symbol_rate: int | None = None
    transmitter: str | None = None
    transmitter_status: str | None = None
    min_elevation_deg: float = Field(default=DEFAULT_MIN_ELEVATION_DEG, ge=0.0, le=90.0)
    # Admin-curated "featured" flag (Task 6). Sourced at the API layer from the
    # FeaturedSatellite table, not the bundled JSON; defaults to not-featured.
    is_featured: bool = False


@lru_cache
def load_catalog() -> dict[int, SatelliteConfig]:
    """Load and cache the bundled satellite catalog keyed by NORAD id."""
    raw = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    catalog: dict[int, SatelliteConfig] = {}
    for entry in raw["satellites"]:
        config = SatelliteConfig.model_validate(entry)
        catalog[config.norad_id] = config
    return catalog


def list_satellites() -> list[SatelliteConfig]:
    """Return all catalog entries, sorted by name (for dashboard dropdowns)."""
    return sorted(load_catalog().values(), key=lambda sat: sat.name)


def get_satellite_config(norad_id: int) -> SatelliteConfig | None:
    """Return the catalog entry for ``norad_id`` or ``None`` if unknown."""
    return load_catalog().get(norad_id)


def resolve_satellite_config(
    norad_id: int,
    *,
    name: str | None = None,
    frequency_hz: int | None = None,
    pipeline: str | None = None,
) -> SatelliteConfig:
    """Merge explicit booking overrides over the catalog, falling back to defaults.

    Explicit values (from a booking request or a custom TLE) always win.
    """
    base = get_satellite_config(norad_id)
    return SatelliteConfig(
        norad_id=norad_id,
        name=name or (base.name if base else f"NORAD {norad_id}"),
        frequency_hz=(
            frequency_hz if frequency_hz is not None else (base.frequency_hz if base else None)
        ),
        pipeline=pipeline if pipeline is not None else (base.pipeline if base else None),
        mode=base.mode if base else None,
        modulation=base.modulation if base else None,
        bandwidth_hz=base.bandwidth_hz if base else None,
        symbol_rate=base.symbol_rate if base else None,
        transmitter=base.transmitter if base else None,
        transmitter_status=base.transmitter_status if base else None,
        min_elevation_deg=base.min_elevation_deg if base else DEFAULT_MIN_ELEVATION_DEG,
    )
