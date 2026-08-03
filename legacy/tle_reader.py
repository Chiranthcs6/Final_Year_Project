from skyfield.api import load
from skyfield.iokit import parse_tle_file

def read_tle(filepath):
    ts = load.timescale()
    with open(filepath, 'rb') as f:
        return list(parse_tle_file(f, ts))

