import os
from dotenv import load_dotenv

def load_config():
    load_dotenv()
    return {
        'lat': float(os.getenv('STATION_LATITUDE', 0)),
        'lon': float(os.getenv('STATION_LONGITUDE', 0)),
        'elev': float(os.getenv('STATION_ELEVATION_M', 0)),
        'port': os.getenv('SERIAL_PORT', '/dev/ttyUSB0'),
        'baud': int(os.getenv('BAUD_RATE', 9600)),
        'tle_file': os.getenv('TLE_FILE', 'satellites.tle'),
        'min_elevation': int(os.getenv('MIN_ELEVATION_DEG', 10)),
        'days_ahead': int(os.getenv('DAYS_AHEAD', 7)),
        'output_dir': os.getenv('OUTPUT_DIR', './recordings'),
        'sdr': {
            'source': os.getenv('SDR_SOURCE', 'rtlsdr'),
            'samplerate': int(os.getenv('SDR_SAMPLERATE', 2048000)),
            'gain': int(os.getenv('SDR_GAIN', 40)),
            'bias': os.getenv('SDR_BIAS', 'false').lower() == 'true'
        }
    }
