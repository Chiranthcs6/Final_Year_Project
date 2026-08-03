# Dhritvan Ground Station - Architecture & Implementation Rules

This project is a distributed satellite tracking system split into two independent services: a high-computation **Server** (Web Access Dashboard, API, Database, Core Calculations) and a low-power **Worker** (Raspberry Pi hardware executor).

## 🏢 Distributed Architecture Rules

### 1. The Server (`/server`)
- **Responsibilities:** Handles all user management, RBAC (Role-Based Access Control), database storage, global pass predictions using Skyfield, and approval request state tracking.
- **Worker Sync API:** Exposes a secure, minimal endpoint for the Worker to pull the finalized execution schedule (flat array of validated passes and raw TLE text blocks) and push telemetry/status updates.

### 2. The Worker (`/worker`)
- **Responsibilities:** Operates as a pure event-driven hardware controller for the YAESU G5500 custom serial interface and RTL-SDR/SatDump signal capture.
- **Offline Autonomy Rule:** Must keep a local, persistent cache (SQLite or encrypted JSON) of its assigned schedule. If the central Server goes offline, the Worker MUST continue tracking scheduled passes completely independently using its cached instructions. When the connection re-establishes, it syncs execution history logs back up.
- **Minimal Footprint:** No heavy APIs or frontend services run here. It uses a lean scheduler (`APScheduler`) to trigger tracking scripts.

## ⚠️ Coding Standards
- **Asynchronous Execution:** Use async/await (`asyncio`) for network requests and sub-process execution. Never block the event loop with `time.sleep()`.
- **Validation:** Use Pydantic models for both API requests on the server and message formatting on the worker sync layer.
- **Robust Serial Math:** Hardware write failures or checksum mismatches over the custom YAESU G5500 serial interface must trigger localized retries without failing the entire tracking window.

## 🛠 Command Quick-Reference
- **Run Server:** `uvicorn src.main:app --reload` (within `/server`)
- **Run Worker:** `python -m src.main` (within `/worker`)
- **Test Command:** `pytest` in respective subdirectories.
