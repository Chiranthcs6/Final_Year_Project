import json
import os

class SatMetadata:
    def __init__(self, norad_id, name, frequency, mode, modulation, pipeline, bandwidth=None, symbol_rate=None):
        self.norad_id = norad_id
        self.name = name
        self.frequency = frequency
        self.mode = mode
        self.modulation = modulation
        self.pipeline = pipeline
        self.bandwidth = bandwidth
        self.symbol_rate = symbol_rate

def load_satellite_config():
    config_path = 'satellites.json'
    with open(config_path, 'r') as f:
        return json.load(f)

def get_satellite_metadata(norad_id):
    config = load_satellite_config()
    sat_id = str(norad_id)
    if sat_id in config['satellites']:
        sat_data = config['satellites'][sat_id]
        return SatMetadata(
            norad_id=norad_id,
            name=sat_data['name'],
            frequency=sat_data['frequency'],
            mode=sat_data['mode'],
            modulation=sat_data['modulation'],
            pipeline=sat_data['pipeline'],
            bandwidth=sat_data.get('bandwidth'),
            symbol_rate=sat_data.get('symbol_rate')
        )
    else:
        return SatMetadata(
            norad_id=norad_id,
            name=f"UNKNOWN-{norad_id}",
            frequency=137500000,
            mode="UNKNOWN",
            modulation="UNKNOWN",
            pipeline="baseband",
            bandwidth=250000
        )

