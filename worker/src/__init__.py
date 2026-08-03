"""Dhritvan Ground Station — Worker tier (Low-Power Raspberry Pi Daemon).

Responsibilities: pull the pre-computed schedule from the server, persist it to a
local offline cache, and drive physical hardware (YAESU G-5500 rotor + RTL-SDR /
SatDump) via an async scheduler.

Isolation (rules.md §1): this tier MUST NOT import ``skyfield``, perform orbital
math, or access the central database. It blindly executes pre-computed arrays.
"""

__version__ = "0.1.0"
