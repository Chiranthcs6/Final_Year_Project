"""Hardware abstraction layer: driver ABCs, value types, and exceptions.

Defines the contracts (``RotorDriver`` / ``SDRDriver``) that the scheduler and
tracker depend on, so the daemon runs identically against real hardware or the
``Mock*`` implementations used in CI (Master Directive 3.3, rules.md §4/§6).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class HardwareError(RuntimeError):
    """Base class for all hardware-layer failures."""


class RotorBoundsError(HardwareError):
    """A requested position is outside the rotor's safe physical limits."""


class RotorCommError(HardwareError):
    """A serial read/write failed or returned a malformed/checksum-bad reply."""


class SDRError(HardwareError):
    """An SDR/SatDump recording could not be started or stopped cleanly."""


@dataclass(frozen=True)
class RotorPosition:
    azimuth_deg: float
    elevation_deg: float

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"(az={self.azimuth_deg:.1f}°, el={self.elevation_deg:.1f}°)"


@dataclass(frozen=True)
class RotorLimits:
    """Physical safety envelope + park position (rules.md §4)."""

    azimuth_min_deg: float
    azimuth_max_deg: float
    elevation_min_deg: float
    elevation_max_deg: float
    park_azimuth_deg: float
    park_elevation_deg: float

    @property
    def park_position(self) -> RotorPosition:
        return RotorPosition(self.park_azimuth_deg, self.park_elevation_deg)

    def validate(self, position: RotorPosition) -> None:
        """Raise :class:`RotorBoundsError` if ``position`` is out of bounds."""
        if not self.azimuth_min_deg <= position.azimuth_deg <= self.azimuth_max_deg:
            raise RotorBoundsError(
                f"azimuth {position.azimuth_deg:.1f}° outside "
                f"[{self.azimuth_min_deg}, {self.azimuth_max_deg}]"
            )
        if not self.elevation_min_deg <= position.elevation_deg <= self.elevation_max_deg:
            raise RotorBoundsError(
                f"elevation {position.elevation_deg:.1f}° outside "
                f"[{self.elevation_min_deg}, {self.elevation_max_deg}]"
            )


@dataclass(frozen=True)
class RecordingSpec:
    """Everything an SDR driver needs to capture one pass."""

    pass_id: int
    norad_id: int
    satellite_name: str
    frequency_hz: int | None
    pipeline: str | None
    sample_rate: int
    gain: float
    source: str
    output_dir: str


class RotorDriver(ABC):
    """Abstract antenna rotor controller."""

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def move_to(self, position: RotorPosition) -> None:
        """Point the antenna. Must validate bounds before moving (rules.md §4)."""

    @abstractmethod
    async def get_position(self) -> RotorPosition: ...

    @abstractmethod
    async def park(self) -> None:
        """Return the antenna to its safe home position."""


class SDRDriver(ABC):
    """Abstract SDR / signal-capture controller."""

    @property
    @abstractmethod
    def is_recording(self) -> bool: ...

    @abstractmethod
    async def start_recording(self, spec: RecordingSpec) -> None: ...

    @abstractmethod
    async def stop_recording(self) -> None:
        """Stop capture and release the device cleanly (rules.md §6)."""
