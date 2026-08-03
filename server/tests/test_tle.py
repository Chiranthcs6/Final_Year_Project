"""Unit tests for Celestrak TLE parsing."""

from __future__ import annotations

import pytest
from src.core.tle import TLEFetchError, _parse_celestrak_tle

# Real Celestrak GP response shape: name line padded with spaces, CRLF endings.
_CELESTRAK = (
    "ISS (ZARYA)             \r\n"
    "1 25544U 98067A   26191.66969573  .00005249  00000+0  10345-3 0  9995\r\n"
    "2 25544  51.6301 183.8741 0006684 279.9238  80.0995 15.48970863575395\r\n"
)


def test_parse_celestrak_tle_ok():
    tle = _parse_celestrak_tle(_CELESTRAK, 25544)
    assert tle.name == "ISS (ZARYA)"
    assert tle.line1.startswith("1 25544")
    assert tle.line2.startswith("2 25544")


def test_parse_celestrak_tle_rejects_not_found():
    with pytest.raises(TLEFetchError):
        _parse_celestrak_tle("No GP data found", 999999)
