"""Tests for rotor drivers: bounds safety, mock behavior, retries, parsing."""

from __future__ import annotations

import pytest
from src.hardware.base import RotorBoundsError, RotorCommError, RotorLimits, RotorPosition
from src.hardware.rotor import MockRotor, YaesuG5500Rotor


def _limits() -> RotorLimits:
    return RotorLimits(0.0, 360.0, 0.0, 180.0, 0.0, 0.0)


def test_limits_validate_accepts_in_range():
    _limits().validate(RotorPosition(180.0, 90.0))  # no raise


def test_limits_validate_rejects_out_of_range():
    with pytest.raises(RotorBoundsError):
        _limits().validate(RotorPosition(10.0, 200.0))  # elevation > 180
    with pytest.raises(RotorBoundsError):
        _limits().validate(RotorPosition(400.0, 10.0))  # azimuth > 360


async def test_mock_rotor_move_and_park():
    rotor = MockRotor(_limits())
    await rotor.connect()
    await rotor.move_to(RotorPosition(123.0, 45.0))
    assert await rotor.get_position() == RotorPosition(123.0, 45.0)
    await rotor.park()
    assert await rotor.get_position() == RotorPosition(0.0, 0.0)


async def test_mock_rotor_rejects_out_of_bounds():
    rotor = MockRotor(_limits())
    with pytest.raises(RotorBoundsError):
        await rotor.move_to(RotorPosition(10.0, 250.0))


def _yaesu() -> YaesuG5500Rotor:
    return YaesuG5500Rotor(
        port="/dev/null", baud_rate=9600, limits=_limits(), timeout_seconds=1.0, max_retries=3
    )


async def test_yaesu_move_validates_bounds_before_io():
    # Out-of-bounds must raise before any serial access, even unconnected.
    with pytest.raises(RotorBoundsError):
        await _yaesu().move_to(RotorPosition(10.0, 300.0))


def test_yaesu_move_command_matches_legacy_format():
    # Legacy rotor_control.py: f"W{azimuth:04d} {elevation:03d}\r"
    rotor = _yaesu()
    assert rotor._format_move_command(RotorPosition(180.0, 90.0)) == b"W0180 090\r"
    assert rotor._format_move_command(RotorPosition(0.0, 0.0)) == b"W0000 000\r"
    assert rotor._format_move_command(RotorPosition(35.6, 12.4)) == b"W0036 012\r"


def test_yaesu_parse_position():
    rotor = _yaesu()
    assert rotor._parse_position("AZ=123 EL=045") == RotorPosition(123.0, 45.0)
    with pytest.raises(RotorCommError):
        rotor._parse_position("no numbers here")


async def test_yaesu_retry_recovers_after_transient_failures():
    rotor = _yaesu()
    attempts = {"n": 0}

    async def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RotorCommError("transient")
        return "ok"

    assert await rotor._with_retries(flaky, action="move") == "ok"
    assert attempts["n"] == 3


async def test_yaesu_retry_exhaustion_raises():
    rotor = _yaesu()

    async def always_fail() -> str:
        raise RotorCommError("nope")

    with pytest.raises(RotorCommError):
        await rotor._with_retries(always_fail, action="query")
