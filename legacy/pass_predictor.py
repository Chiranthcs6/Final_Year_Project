from skyfield.api import load, wgs84
from satellite_config import get_satellite_metadata

class SatPass:
    def __init__(self, name, norad_id, rise_time, rise_az, rise_el, max_time, max_az, max_el,
                 set_time, set_az, set_el, duration_min, metadata=None):
        self.name = name
        self.norad_id = norad_id
        self.rise_time = rise_time
        self.rise_azimuth = rise_az
        self.rise_elevation = rise_el
        self.max_time = max_time
        self.max_azimuth = max_az
        self.max_elevation = max_el
        self.set_time = set_time
        self.set_azimuth = set_az
        self.set_elevation = set_el
        self.duration_minutes = duration_min
        self.metadata = metadata

def predict_passes(satellites, lat, lon, altitude_m=0, min_elevation=0, days=7):
    ts = load.timescale()
    observer = wgs84.latlon(lat, lon, elevation_m=altitude_m)
    start_time = ts.now()
    end_time = start_time + days

    passes = []

    for sat in satellites:
        times, events = sat.find_events(observer, start_time, end_time, altitude_degrees=min_elevation)
        for i in range(0, len(events) - 2, 3):
            if events[i] == 0 and events[i + 1] == 1 and events[i + 2] == 2:
                rise_time, max_time, set_time = times[i], times[i + 1], times[i + 2]
                rise_pos = (sat - observer).at(rise_time)
                max_pos = (sat - observer).at(max_time)
                set_pos = (sat - observer).at(set_time)
                rise_alt, rise_az, _ = rise_pos.altaz()
                max_alt, max_az, _ = max_pos.altaz()
                set_alt, set_az, _ = set_pos.altaz()
                duration_min = (set_time.tt - rise_time.tt) * 24 * 60

                norad_id = sat.model.satnum if hasattr(sat.model, 'satnum') else 0
                metadata = get_satellite_metadata(norad_id)

                sat_pass = SatPass(
                    name=sat.name,
                    norad_id=norad_id,
                    rise_time=rise_time,
                    rise_az=rise_az.degrees,
                    rise_el=rise_alt.degrees,
                    max_time=max_time,
                    max_az=max_az.degrees,
                    max_el=max_alt.degrees,
                    set_time=set_time,
                    set_az=set_az.degrees,
                    set_el=set_alt.degrees,
                    duration_min=duration_min,
                    metadata=metadata
                )

                passes.append(sat_pass)

    passes.sort(key=lambda p: p.rise_time.tt)
    return passes

