# Ground Station Domain Logic & Permission Matrices

This guide details specific operational parameters, user logic, and custom hardware definitions for the AI engine.

## 1. Role-Based Access Control (RBAC) & Prioritization
The system operates on a dual-role matrix: **Admin** and **Regular User**.

### Admin (Owner)
- Full authority over hardware settings, network config, and database entries.
- Schedules passes directly without approval.
- **Preemption Rule:** Admin-scheduled passes are given the highest absolute priority. If an Admin pass overlaps with any other scheduled task, the other task is automatically overridden, modified, or dropped.

### Regular User
- Access to view the dashboard, real-time tracking streams, and historical telemetry data.
- Can submit requests to book/track a satellite pass.
- **Approval Lifecycle:** Regular user passes remain in a `PENDING_APPROVAL` state. They cannot be synchronized to the Worker until an Admin explicitly signs off via the Web Dashboard.

## 2. Hardware Interfaces & Domain Rules

### YAESU G5500 Custom Serial Interface
- The worker communicates with a custom tracking controller over a serial port (e.g., `/dev/ttyUSB0`).
- Commands sent to the controller must explicitly conform to the custom input syntax defined in the legacy driver system.
- Ensure proper parsing of azimuth and elevation targets to avoid issuing out-of-bounds positioning.

### RTL-SDR & SatDump Recording
- Configured specifically for low-overhead IQ baseband recording or on-the-fly demodulation via SatDump CLI utilities using an attached RTL-SDR dongle.
- File outputs must be indexed using minimal space footprints locally before uploading or linking logs to the server.

### Offline Operation Strategy
- The Worker checks the Server for updates every $X$ minutes (heartbeat signal).
- The payload sent to the Worker contains fully pre-computed target lists (`Satellite Name`, `NORAD ID`, `AOS timestamp`, `LOS timestamp`, `Tracking Paths`, `TLE block`).
- The Worker does not calculate orbits natively unless completely isolated long-term; it relies blindly on the pre-computed schedule arrays to minimize Raspberry Pi CPU usage.
