"""Common SatDump pipelines offered in the dashboard's pass-scheduling form.

Users pick one of these OR type a fully custom pipeline id (any SatDump pipeline
name), or select "baseband" to record raw IQ. This list is advisory metadata —
the booking accepts any pipeline string.
"""

from __future__ import annotations

from pydantic import BaseModel


class PipelineInfo(BaseModel):
    id: str
    name: str
    description: str


COMMON_PIPELINES: list[PipelineInfo] = [
    PipelineInfo(id="noaa_apt", name="NOAA APT", description="NOAA 15/18/19 VHF APT imagery"),
    PipelineInfo(
        id="meteor_m2-x_lrpt", name="METEOR M2-x LRPT", description="METEOR-M2 series VHF LRPT"
    ),
    PipelineInfo(id="meteor_m2_lrpt", name="METEOR M2 LRPT", description="Original METEOR-M2 LRPT"),
    PipelineInfo(id="noaa_hrpt", name="NOAA HRPT", description="NOAA L-band HRPT"),
    PipelineInfo(id="metop_ahrpt", name="MetOp AHRPT", description="MetOp L-band AHRPT"),
    PipelineInfo(id="fengyun_ahrpt", name="Fengyun AHRPT", description="Fengyun-3 L-band AHRPT"),
    PipelineInfo(
        id="baseband",
        name="Baseband IQ (raw record)",
        description="Record raw IQ baseband (satdump record --baseband_format ziq)",
    ),
]


def list_pipelines() -> list[PipelineInfo]:
    return COMMON_PIPELINES
