"""Orbital pass prediction (refactor of legacy ``pass_predictor.py``).

Uses Skyfield's SGP4 propagation to compute AOS/LOS, peak elevation, and the
azimuth/elevation track the worker will follow. Skyfield is CPU-bound and
synchronous, so every computation is dispatched to a worker thread via
``asyncio.to_thread`` — the FastAPI event loop is never blocked (rules.md §5).

Skyfield's built-in timescale is used (``builtin=True``) so prediction needs no
planetary ephemeris download; only the TLE lines are required.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from skyfield.api import EarthSatellite, load, wgs84

from .tle import TLE

# find_events() event codes.
_RISE = 0
_SET = 2


class PredictedPass(BaseModel):
    aos: datetime
    los: datetime
    max_elevation_deg: float
    # Each point: {"t": unix-epoch-seconds UTC, "az": deg, "el": deg}
    track_points: list[dict[str, float]]


class GroundTrackPoint(BaseModel):
    t: float  # unix-epoch seconds (UTC)
    lat: float
    lon: float
    alt_km: float


def _as_utc(value: datetime) -> datetime:
    """Coerce to a timezone-aware UTC datetime (assume UTC if naive)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _sample_track(
    difference: object,
    timescale: object,
    aos: datetime,
    los: datetime,
    step_seconds: int,
) -> tuple[list[dict[str, float]], float]:
    """Sample az/el across ``[aos, los]`` at ``step_seconds`` resolution."""
    span = max((los - aos).total_seconds(), 0.0)
    steps = max(int(span // step_seconds), 1)
    stamps = [aos + timedelta(seconds=i * step_seconds) for i in range(steps + 1)]
    if stamps[-1] < los:
        stamps.append(los)

    t_array = timescale.from_datetimes(stamps)  # type: ignore[attr-defined]
    topocentric = difference.at(t_array)  # type: ignore[attr-defined]
    altitudes, azimuths, _ = topocentric.altaz()

    points: list[dict[str, float]] = []
    max_elevation = -90.0
    for stamp, alt_deg, az_deg in zip(stamps, altitudes.degrees, azimuths.degrees, strict=True):
        elevation = float(alt_deg)
        points.append({"t": stamp.timestamp(), "az": float(az_deg) % 360.0, "el": elevation})
        max_elevation = max(max_elevation, elevation)
    return points, max_elevation


def _predict_sync(
    tle: TLE,
    latitude: float,
    longitude: float,
    elevation_m: float,
    start: datetime,
    end: datetime,
    min_elevation_deg: float,
    step_seconds: int,
    max_passes: int | None,
) -> list[PredictedPass]:
    timescale = load.timescale(builtin=True)
    satellite = EarthSatellite(tle.line1, tle.line2, tle.name, timescale)
    observer = wgs84.latlon(latitude, longitude, elevation_m=elevation_m)
    difference = satellite - observer

    t0 = timescale.from_datetime(start)
    t1 = timescale.from_datetime(end)
    times, events = satellite.find_events(observer, t0, t1, altitude_degrees=min_elevation_deg)

    windows: list[tuple[datetime, datetime]] = []
    open_aos: datetime | None = None
    for event_time, event_code in zip(times, events, strict=True):
        stamp = event_time.utc_datetime()
        if event_code == _RISE:
            open_aos = stamp
        elif event_code == _SET:
            aos = open_aos if open_aos is not None else start  # sat already up at window start
            windows.append((aos, stamp))
            open_aos = None
    if open_aos is not None:  # still up at window end
        windows.append((open_aos, end))

    predicted: list[PredictedPass] = []
    for aos, los in windows:
        points, max_elevation = _sample_track(difference, timescale, aos, los, step_seconds)
        predicted.append(
            PredictedPass(aos=aos, los=los, max_elevation_deg=max_elevation, track_points=points)
        )
        if max_passes is not None and len(predicted) >= max_passes:
            break
    return predicted


async def predict_passes(
    tle: TLE,
    *,
    latitude: float,
    longitude: float,
    elevation_m: float,
    start: datetime,
    end: datetime,
    min_elevation_deg: float = 10.0,
    step_seconds: int = 15,
    max_passes: int | None = None,
) -> list[PredictedPass]:
    """Predict all passes of ``tle`` over the observer within ``[start, end]``."""
    return await asyncio.to_thread(
        _predict_sync,
        tle,
        latitude,
        longitude,
        elevation_m,
        _as_utc(start),
        _as_utc(end),
        min_elevation_deg,
        step_seconds,
        max_passes,
    )


async def sample_window(
    tle: TLE,
    *,
    latitude: float,
    longitude: float,
    elevation_m: float,
    aos: datetime,
    los: datetime,
    step_seconds: int = 15,
) -> tuple[list[dict[str, float]], float]:
    """Compute the az/el track + peak elevation for an explicit ``[aos, los]``."""

    def _run() -> tuple[list[dict[str, float]], float]:
        timescale = load.timescale(builtin=True)
        satellite = EarthSatellite(tle.line1, tle.line2, tle.name, timescale)
        observer = wgs84.latlon(latitude, longitude, elevation_m=elevation_m)
        difference = satellite - observer
        return _sample_track(difference, timescale, _as_utc(aos), _as_utc(los), step_seconds)

    return await asyncio.to_thread(_run)


def _ground_track_sync(
    tle: TLE, start: datetime, minutes: int, step_seconds: int
) -> list[GroundTrackPoint]:
    timescale = load.timescale(builtin=True)
    satellite = EarthSatellite(tle.line1, tle.line2, tle.name, timescale)
    steps = max(minutes * 60 // step_seconds, 1)
    stamps = [start + timedelta(seconds=i * step_seconds) for i in range(steps + 1)]
    subpoint = wgs84.subpoint(satellite.at(timescale.from_datetimes(stamps)))
    latitudes = subpoint.latitude.degrees
    longitudes = subpoint.longitude.degrees
    altitudes = subpoint.elevation.km

    points: list[GroundTrackPoint] = []
    for stamp, lat, lon, alt in zip(stamps, latitudes, longitudes, altitudes, strict=True):
        points.append(
            GroundTrackPoint(t=stamp.timestamp(), lat=float(lat), lon=float(lon), alt_km=float(alt))
        )
    return points


async def ground_track(
    tle: TLE, *, start: datetime, minutes: int = 95, step_seconds: int = 60
) -> list[GroundTrackPoint]:
    """Sub-satellite (lat/lon/alt) ground track from ``start`` for ``minutes``."""
    return await asyncio.to_thread(_ground_track_sync, tle, _as_utc(start), minutes, step_seconds)
