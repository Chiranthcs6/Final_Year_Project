"""Dhritvan Ground Station — Server tier (High-Computation Mediator).

Responsibilities: user management, RBAC, database state, Skyfield-based orbital
prediction, conflict resolution, and the Worker synchronization API.

Isolation (rules.md §1): this tier MUST NOT import hardware drivers
(``pyserial``, Hamlib, RTL-SDR utilities) or open local physical ports.
"""

__version__ = "0.1.0"
