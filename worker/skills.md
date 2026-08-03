# Worker Module Focus: Low-Power Hardware Daemon

You are operating inside the **Worker** context designed to run on a Raspberry Pi. This system must remain lean, highly efficient, and extremely resilient to network issues.

## 🛠 Technology Stack
- **Runtime:** Python 3.11+ minimal footprint, containerized with Podman/Docker.
- **Task Runner:** APScheduler (AsyncIOScheduler)
- **Hardware Interaction:** `pyserial` for rotor control, `asyncio.subprocess` for SatDump CLI commands.

## 📌 Implementation Rules
1. **Offline Autonomy Strategy:**
   - Utilize a local SQLite instance or flat JSON store to save the synchronized itinerary from the server.
   - If a heartbeat to the server fails, the tracking queue must transparently pivot to parsing this local cache.
   - Queue up tracking jobs cleanly via APScheduler without creating blocking `time.sleep` chains.
2. **Custom YAESU G5500 Serial Drivers:**
   - Follow the legacy `rotor_control.py` serial input syntax exactly. 
   - All write operations to the serial port must use an asynchronous mutex lock (`asyncio.Lock()`) to prevent concurrent message corruption.
3. **RTL-SDR Capture Optimization:**
   - Launch SatDump via sub-processes ensuring CPU threads are managed carefully so as not to stall the physical tracking routines on the Pi.
