import json
import os
from datetime import datetime, timedelta
import requests

class SatMetadata:
    def __init__(self, norad_id, name, frequency, mode, modulation, pipeline):
        self.norad_id = norad_id
        self.name = name
        self.frequency = frequency
        self.mode = mode
        self.modulation = modulation
        self.pipeline = pipeline

PIPELINE_MAP = {
    'APT': 'noaa_apt',
    'LRPT': 'meteor_m2_lrpt', 
    'HRPT': 'noaa_hrpt',
    'AHRPT': 'metop_ahrpt',
    'DCS': 'goes_gvar',
    'CW': 'generic_cw',
    'FSK': 'generic_fsk',
    'AFSK': 'generic_afsk',
    'BPSK': 'generic_bpsk'
}

PRIORITY_ORDER = ['HRPT', 'AHRPT', 'LRPT', 'APT', 'DCS', 'BPSK', 'FSK', 'AFSK', 'CW']

def get_cache_path():
    cache_dir = os.path.expanduser('~/.cache/sattrack')
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, 'metadata.json')

def load_cache():
    cache_path = get_cache_path()
    if os.path.exists(cache_path):
        try:
            with open(cache_path, 'r') as f:
                data = json.load(f)
            if datetime.fromisoformat(data['updated']) > datetime.now() - timedelta(days=7):
                return data['satellites']
        except:
            pass
    return {}

def save_cache(satellites):
    cache_path = get_cache_path()
    with open(cache_path, 'w') as f:
        json.dump({
            'updated': datetime.now().isoformat(),
            'satellites': satellites
        }, f)

def infer_pipeline(mode, satellite_name):
    mode_upper = mode.upper()
    if mode_upper in PIPELINE_MAP:
        pipeline = PIPELINE_MAP[mode_upper]

        if pipeline == 'noaa_hrpt' and 'METEOR' in satellite_name.upper():
            return 'meteor_hrpt'
        if pipeline == 'meteor_m2_lrpt' and 'METEOR' not in satellite_name.upper():
            return 'fengyun_mpt'

        return pipeline

    return 'generic_baseband'

def get_satellite_metadata(norad_id):
    cache = load_cache()

    if str(norad_id) in cache:
        meta = cache[str(norad_id)]
        return SatMetadata(norad_id, meta['name'], meta['frequency'], 
                          meta['mode'], meta['modulation'], meta['pipeline'])

    try:
        url = f"https://db.satnogs.org/api/satellites/{norad_id}/"
        response = requests.get(url, timeout=10)
        if response.status_code != 200:
            return None

        sat_data = response.json()

        url = f"https://db.satnogs.org/api/transmitters/?satellite={norad_id}"
        response = requests.get(url, timeout=10)
        if response.status_code != 200:
            return None

        transmitters = response.json()
        if not transmitters:
            return None

        active_transmitters = [t for t in transmitters if t['status'] == 'active']
        if not active_transmitters:
            active_transmitters = transmitters

        best_tx = None
        for mode in PRIORITY_ORDER:
            for tx in active_transmitters:
                if tx.get('mode', '').upper() == mode:
                    best_tx = tx
                    break
            if best_tx:
                break

        if not best_tx:
            best_tx = active_transmitters[0]

        name = sat_data.get('name', f'SAT_{norad_id}')
        frequency = best_tx.get('downlink_low', 0)
        mode = best_tx.get('mode', 'UNKNOWN')
        modulation = best_tx.get('modulation', 'UNKNOWN')
        pipeline = infer_pipeline(mode, name)

        metadata = {
            'name': name,
            'frequency': frequency,
            'mode': mode,
            'modulation': modulation,
            'pipeline': pipeline
        }

        cache[str(norad_id)] = metadata
        save_cache(cache)

        return SatMetadata(norad_id, name, frequency, mode, modulation, pipeline)

    except Exception:
        return None

