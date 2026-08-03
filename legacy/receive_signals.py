import os
import subprocess
import time
import threading
from datetime import datetime

def generate_filename(norad_id, sat_name, timestamp=None, mode="live"):
    if not timestamp:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = "".join(c for c in sat_name if c.isalnum() or c in "_-")
    return f"{norad_id}_{safe_name}_{timestamp}_{mode}"

def start_satdump_live(metadata, output_dir, sdr_config):
    if not metadata or not metadata.frequency:
        print("no freq for live")
        return None

    os.makedirs(output_dir, exist_ok=True)
    filename = generate_filename(metadata.norad_id, metadata.name, mode="live")
    output_path = os.path.join(output_dir, filename)

    cmd = [
        'satdump', 'live',
        metadata.pipeline,
        output_path,
        '--source', sdr_config['source'],
        '--frequency', str(int(metadata.frequency)),
        '--samplerate', str(sdr_config['samplerate']),
        '--gain', str(sdr_config['gain'])
    ]

    if sdr_config.get('bias', False):
        cmd.append('--bias')

    print(f"live cmd: {' '.join(cmd)}")

    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
                                 bufsize=1, universal_newlines=True)


        time.sleep(3)
        if process.poll() is None:
            print("live ok")
            return process
        else:
            print("live failed on startup")
            return None
    except Exception as e:
        print(f"live error: {e}")
        return None

def start_satdump_baseband_recording(metadata, output_dir, sdr_config):
    os.makedirs(output_dir, exist_ok=True)
    filename = generate_filename(metadata.norad_id, metadata.name, mode="baseband")
    output_path = os.path.join(output_dir, filename)

    cmd = [
        'satdump', 'record',
        output_path,
        '--source', sdr_config['source'],
        '--frequency', str(int(metadata.frequency)),
        '--samplerate', str(sdr_config['samplerate']),
        '--gain', str(sdr_config['gain']),
        '--baseband_format', 'ziq'
    ]

    if sdr_config.get('bias', False):
        cmd.append('--bias')

    print(f"baseband cmd: {' '.join(cmd)}")

    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 bufsize=1, universal_newlines=True)

        print("baseband ok")
        return process
    except Exception as e:
        print(f"baseband error: {e}")
        return None

def start_satdump_recording(metadata, output_dir, sdr_config):
    if metadata.pipeline != "baseband":
        print("trying live")
        process = start_satdump_live(metadata, output_dir, sdr_config)
        if process:
            return process, "live"

    print("trying baseband")
    process = start_satdump_baseband_recording(metadata, output_dir, sdr_config)
    if process:
        return process, "baseband"

    print("all recording failed")
    return None, None

def stop_satdump_recording(process_info):
    if not process_info:
        return

    process, mode = process_info
    if process and process.poll() is None:
        print(f"stopping {mode}")
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            print("force kill")
            process.kill()
            process.wait()
