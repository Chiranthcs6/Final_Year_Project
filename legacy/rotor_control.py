import serial
import time
from skyfield.api import load

def park_rotor(port, baud):
    try:
        with serial.Serial(port, baud, timeout=2) as ser:
            ser.write(f"W{0:04d} {0:03d}\r".encode())
    except Exception as e:
        print(f"Error: {e}")

def set_rotor(port, baud, azimuth, elevation):
    try:
        with serial.Serial(port, baud, timeout=2) as ser:
            ser.write(f"W{azimuth:04d} {elevation:03d}\r".encode())
    except Exception as e:
        print(f"Error: {e}")

class RotorTracker:
    def __init__(self, port, baud):
        self.port = port
        self.baud = baud
        self.tracking = False

    def track_pass(self, sat_pass):
        self.tracking = True
        wait = (sat_pass.rise_time.tt - load.timescale().now().tt) * 86400
        if wait > 0:
            time.sleep(wait)

        t0 = time.time()
        duration = (sat_pass.set_time.tt - sat_pass.rise_time.tt) * 86400

        while self.tracking and time.time() - t0 < duration:
            p = (time.time() - t0) / duration
            if p <= 0.5:
                az = sat_pass.rise_azimuth + p * 2 * (sat_pass.max_azimuth - sat_pass.rise_azimuth)
                el = sat_pass.rise_elevation + p * 2 * (sat_pass.max_elevation - sat_pass.rise_elevation)
            else:
                az = sat_pass.max_azimuth + (p - 0.5) * 2 * (sat_pass.set_azimuth - sat_pass.max_azimuth)
                el = sat_pass.max_elevation + (p - 0.5) * 2 * (sat_pass.set_elevation - sat_pass.max_elevation)

            set_rotor(self.port, self.baud, int(az), int(el))
            time.sleep(1)

        self.tracking = False

    def stop(self):
        self.tracking = False

