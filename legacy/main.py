import time
import threading
from skyfield.api import load
from tle_reader import read_tle
from pass_predictor import predict_passes
from rotor_control import RotorTracker, park_rotor, set_rotor
from receive_signals import start_satdump_recording, stop_satdump_recording
from detect_overlap import remove_overlapping_passes
from config import load_config

def track_satellite_pass(rotor, sat_pass, recording_info):
    try:
        print(f"tracking {sat_pass.name}")
        rotor.track_pass(sat_pass)
    except:
        print("track error")
    finally:
        if recording_info and recording_info[0]:
            stop_satdump_recording(recording_info)
            print("rec stopped")

def get_time_gap_secs(pass1, pass2):
    return (pass2.rise_time.tt - pass1.set_time.tt) * 86400

def main():
    cfg = load_config()
    rotor = RotorTracker(cfg['port'], cfg['baud'])
    park_rotor(cfg['port'], cfg['baud'])

    try:
        while True:
            satellites = read_tle(cfg['tle_file'])
            all_passes = predict_passes(satellites, cfg['lat'], cfg['lon'], cfg['elev'], cfg['min_elevation'], cfg['days_ahead'])

            if not all_passes:
                print("no pass")
                time.sleep(3600)
                continue

            filtered_passes = remove_overlapping_passes(all_passes)
            if not filtered_passes:
                time.sleep(3600)
                continue

            for i, current_pass in enumerate(filtered_passes):
                ts = load.timescale()
                wait_sec = (current_pass.rise_time.tt - ts.now().tt) * 86400

                if wait_sec < 0:
                    continue

                print(f"wait {int(wait_sec)}s for {current_pass.name}")

                if wait_sec > 300:
                    time.sleep(wait_sec - 300)

                print(f"pre-pos rotor for {current_pass.name}")
                set_rotor(cfg['port'], cfg['baud'], int(current_pass.rise_azimuth), int(current_pass.rise_elevation))

                remaining_wait = (current_pass.rise_time.tt - load.timescale().now().tt) * 86400
                if remaining_wait > 0:
                    time.sleep(remaining_wait)

                recording_info = start_satdump_recording(current_pass.metadata, cfg['output_dir'], cfg['sdr'])
                if recording_info and recording_info[0]:
                    print(f"rec started {recording_info[1]}")
                else:
                    print("rec failed")

                track_thread = threading.Thread(target=track_satellite_pass, args=(rotor, current_pass, recording_info))
                track_thread.start()
                track_thread.join()

                if i + 1 < len(filtered_passes):
                    next_pass = filtered_passes[i + 1]
                    gap = get_time_gap_secs(current_pass, next_pass)
                    if gap > 300:
                        print("gap >1h, parking")
                        park_rotor(cfg['port'], cfg['baud'])
                else:
                    park_rotor(cfg['port'], cfg['baud'])

            park_rotor(cfg['port'], cfg['baud'])

    except KeyboardInterrupt:
        rotor.stop()
        park_rotor(cfg['port'], cfg['baud'])

if __name__ == "__main__":
    main()

