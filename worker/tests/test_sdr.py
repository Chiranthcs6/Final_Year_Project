"""Tests for the SatDump SDR argument building (live / baseband / bias)."""

from __future__ import annotations

from src.hardware.base import RecordingSpec
from src.hardware.sdr import SatDumpSDR


def _spec(pipeline: str | None) -> RecordingSpec:
    return RecordingSpec(
        pass_id=7,
        norad_id=25544,
        satellite_name="ISS",
        frequency_hz=137_100_000,
        pipeline=pipeline,
        sample_rate=2_400_000,
        gain=40.0,
        source="rtlsdr",
        output_dir="/tmp/rec",
    )


def _sdr(*, bias: bool = False, baseband_format: str = "ziq") -> SatDumpSDR:
    return SatDumpSDR(
        binary="satdump",
        source="rtlsdr",
        sample_rate=2_400_000,
        gain=40.0,
        output_dir="/tmp/rec",
        bias=bias,
        baseband_format=baseband_format,
    )


def test_live_args_use_live_and_pipeline():
    args = _sdr()._build_live_args(_spec("noaa_apt"))
    assert args[:3] == ["satdump", "live", "noaa_apt"]
    assert "--frequency" in args and "137100000" in args
    assert "--source" in args and "rtlsdr" in args
    assert "--bias" not in args


def test_bias_flag_added_when_enabled():
    assert "--bias" in _sdr(bias=True)._build_live_args(_spec("noaa_apt"))


def test_baseband_args_use_record_and_format():
    args = _sdr(baseband_format="ziq")._build_baseband_args(_spec("baseband"))
    assert args[:2] == ["satdump", "record"]
    assert "--baseband_format" in args and "ziq" in args


def test_is_recording_false_initially():
    assert _sdr().is_recording is False
