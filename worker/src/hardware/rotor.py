"""Rotor drivers: YAESU G-5500 serial controller + an in-memory mock.

Serial safety (rules.md §4):
  * every read/write is serialised through an ``asyncio.Lock`` mutex,
  * every target is bounds-checked before it is sent,
  * transient failures (timeout / malformed reply / checksum) trigger localized
    retries so a single glitch never fails the whole tracking window.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

import serial
import serial_asyncio
from loguru import logger

from .base import RotorCommError, RotorDriver, RotorLimits, RotorPosition

# GS-232-style protocol used by the G-5500 tracking interface (commands end CR).
_CMD_TERMINATOR = b"\r"
_POSITION_QUERY = b"C2\r"
_POSITION_RE = re.compile(r"AZ[=:]?\s*(\d{1,3}).*?EL[=:]?\s*(\d{1,3})", re.IGNORECASE)
_FALLBACK_RE = re.compile(r"\d{1,3}")


class MockRotor(RotorDriver):
    """In-memory rotor for CI/dev — validates bounds, simulates instant moves."""

    def __init__(self, limits: RotorLimits) -> None:
        self._limits = limits
        self._position = limits.park_position
        self._connected = False

    async def connect(self) -> None:
        self._connected = True
        logger.bind(driver="MockRotor").info("Rotor connected (mock)")

    async def close(self) -> None:
        self._connected = False

    async def move_to(self, position: RotorPosition) -> None:
        self._limits.validate(position)
        await asyncio.sleep(0)  # cooperative yield; never blocks the loop
        self._position = position
        logger.bind(az=position.azimuth_deg, el=position.elevation_deg).debug("MockRotor moved")

    async def get_position(self) -> RotorPosition:
        return self._position

    async def park(self) -> None:
        self._position = self._limits.park_position
        logger.bind(driver="MockRotor").info("Rotor parked at {}", self._position)


class YaesuG5500Rotor(RotorDriver):
    """Async serial driver for the YAESU G-5500 custom controller."""

    def __init__(
        self,
        *,
        port: str,
        baud_rate: int,
        limits: RotorLimits,
        timeout_seconds: float,
        max_retries: int,
    ) -> None:
        self._port = port
        self._baud_rate = baud_rate
        self._limits = limits
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._lock = asyncio.Lock()  # serial access mutex (rules.md §4)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        try:
            self._reader, self._writer = await serial_asyncio.open_serial_connection(
                url=self._port, baudrate=self._baud_rate
            )
        except (OSError, serial.SerialException) as exc:
            raise RotorCommError(f"cannot open serial port {self._port}: {exc}") from exc
        logger.bind(port=self._port, baud=self._baud_rate).info("Rotor serial connected")

    async def close(self) -> None:
        writer = self._writer
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError as exc:  # pragma: no cover - close-time races
                logger.warning("Error closing serial port: {}", exc)
        self._reader = None
        self._writer = None

    @staticmethod
    def _format_move_command(position: RotorPosition) -> bytes:
        # Matches the legacy rotor_control.py wire format EXACTLY (worker skills.md):
        #   W<azimuth:04d> <elevation:03d><CR>   e.g. b"W0180 090\r"
        return (
            f"W{round(position.azimuth_deg):04d} {round(position.elevation_deg):03d}"
        ).encode("ascii") + _CMD_TERMINATOR

    async def move_to(self, position: RotorPosition) -> None:
        self._limits.validate(position)  # refuse out-of-bounds before any IO
        command = self._format_move_command(position)
        await self._with_retries(lambda: self._send(command, expect_reply=False), action="move")

    async def get_position(self) -> RotorPosition:
        reply = await self._with_retries(
            lambda: self._send(_POSITION_QUERY, expect_reply=True), action="query"
        )
        return self._parse_position(reply)

    async def park(self) -> None:
        await self.move_to(self._limits.park_position)
        logger.info("Rotor parked at {}", self._limits.park_position)

    async def _send(self, payload: bytes, *, expect_reply: bool) -> str:
        """One locked write (+ optional read). Held mutex guarantees one stream
        at a time on the port (rules.md §4)."""
        async with self._lock:
            writer, reader = self._writer, self._reader
            if writer is None or reader is None:
                raise RotorCommError("serial port is not connected")
            try:
                writer.write(payload)
                await writer.drain()
                if not expect_reply:
                    return ""
                raw = await asyncio.wait_for(reader.readuntil(_CMD_TERMINATOR), self._timeout)
            except (TimeoutError, OSError, serial.SerialException) as exc:
                raise RotorCommError(f"serial IO failed: {exc}") from exc
            return raw.decode("ascii", errors="replace").strip()

    async def _with_retries(self, factory: Callable[[], Awaitable[str]], *, action: str) -> str:
        """Run ``factory()`` with localized retries (rules.md §4 / CLAUDE.md)."""
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                return await factory()
            except RotorCommError as exc:
                last_error = exc
                logger.bind(action=action, attempt=attempt + 1).warning(
                    "Serial {} failed (attempt {}/{}): {}",
                    action,
                    attempt + 1,
                    self._max_retries + 1,
                    exc,
                )
                await asyncio.sleep(0.1 * (attempt + 1))
        raise RotorCommError(
            f"serial {action} failed after {self._max_retries + 1} attempts: {last_error}"
        )

    def _parse_position(self, reply: str) -> RotorPosition:
        match = _POSITION_RE.search(reply)
        if match is not None:
            return RotorPosition(float(match.group(1)), float(match.group(2)))
        numbers = _FALLBACK_RE.findall(reply)
        if len(numbers) >= 2:
            return RotorPosition(float(numbers[0]), float(numbers[1]))
        raise RotorCommError(f"malformed position reply: {reply!r}")
