# Dhritvan Ground Station - Core Engineering Rules & Immutable Guardrails

This file defines the strict, non-negotiable architectural boundaries and safety rules for the Dhritvan Space Lab Ground Station codebase. All automated AI agents, refactoring scripts, and human developers MUST adhere to these rules without exception.

---

## 1. Architectural Isolation (The Golden Rule)
The system is strictly divided into a two-tier distributed architecture: `/server` (High-Computation Mediator) and `/worker` (Low-Power Hardware Daemon).
* **NEVER leak responsibilities across tiers:**
  * The `/worker` MUST NEVER import orbital prediction libraries (`skyfield`), perform coordinate calculations, or directly access the central database[cite: 9]. Its sole job is to execute pre-calculated arrays and manage physical hardware.
  * The `/server` MUST NEVER import hardware drivers (`pyserial`, Hamlib, RTL-SDR utilities) or attempt to open local physical ports[cite: 1, 8].
* **Read-Only Legacy Code:** The `/legacy` directory is preserved strictly as a behavioral reference[cite: 1, 8, 9]. DO NOT modify, import from, or add new features to files inside `/legacy`.

---

## 2. Worker Autonomy & Offline Resilience
The Raspberry Pi worker must be treated as an edge device deployed in an unstable network environment.
* **No Network Dependency for Execution:** The Worker must never fail a physical tracking pass simply because the Server is unreachable. All scheduled execution instructions (AOS/LOS times, azimuth/elevation vectors, SatDump pipelines) MUST be persisted immediately upon receipt into a local offline cache (SQLite or encrypted JSON).
* **Graceful Degradation:** If the heartbeat or synchronization loop fails, the Worker MUST silently fall back to its local database and continue tracking operations uninterrupted until network connectivity is restored.

---

## 3. RBAC & Preemption Security Mandates
User permission boundaries must be enforced at both the API routing and database schema levels.
* **Strict Gatekeeping — no auto-approval for anyone:** EVERY booking — regular user *and* Admin — is created with a `PENDING_APPROVAL` status. There is no code path that sets a pass to `APPROVED` at creation time, regardless of who books it; an Admin's own booking goes through the same explicit approval step as everyone else's. Never allow an endpoint to synchronize unapproved requests down to the Worker.
* **Admin Preemption — at approval, not at booking:** Admin priority still wins any conflict, but preemption/truncation of lower-priority passes happens only at the moment an Admin *explicitly approves* a pass (via the Admin approval queue), not automatically when a pass is booked. On approval the core scheduling engine re-resolves the conflicting set and preempts, truncates, or drops the lower-priority task without throwing an error[cite: 3] — the Admin's deliberate approval choice is what triggers and determines that resolution.

---

## 4. Hardware Safety Interlocks & Serial Guardrails
Physical hardware damage can occur if erroneous commands are sent over serial interfaces[cite: 4, 8].
* **Thread-Safe Serial Access:** Hardware ports (e.g., `/dev/ttyUSB0`) can only handle one stream at a time[cite: 1, 4]. Every read/write operation targeting the Yaesu G-5500 custom controller MUST be wrapped in an asynchronous mutex (`asyncio.Lock()`).
* **Boundary Validation:** Before sending any movement command to the rotor, the software must validate that target coordinates fall within physical limits:
  * Elevation MUST be constrained between `0°` and `180°` (never command below `0°` into the ground)[cite: 5, 8].
  * Azimuth MUST be constrained between `0°` and `360°` (or `450°` if utilizing mechanical overlap).
* **Automated Safe-State Parking:** If a tracking thread encounters an unhandled hardware exception, signal loss, or if no passes occur within a 60-minute window, the system MUST automatically issue a command to park the rotor at its safe home position[cite: 8].

---

## 5. Code Quality & Asynchronous Standards
To transition from legacy scripts to a production-grade system, strict coding standards apply across all new modules:
* **Zero Blocking Sleep:** NEVER use `time.sleep()` for waiting or scheduling[cite: 8]. Use `asyncio.sleep()` for short asynchronous pauses, and `APScheduler` (or equivalent async state machines) for timed task execution.
* **No Bare Exceptions:** NEVER use bare `except:` or catch-all `except Exception: pass` blocks that swallow stack traces[cite: 6, 8]. Catch specific exceptions (e.g., `serial.SerialTimeoutException`, `httpx.ConnectError`, `ValueError`) and log them cleanly.
* **Mandatory Structured Logging:** Never use raw `print()` statements for telemetry or debugging[cite: 8]. All output must flow through `loguru` (or structured JSON logging) with explicit log levels (`INFO`, `WARNING`, `ERROR`, `CRITICAL`) and contextual metadata (e.g., `norad_id`, `azimuth`, `pipeline`).
* **Type Safety & Data Validation:** Every function must use Python type hints. All external data boundaries (environment variables, API JSON payloads, serial command strings) must be validated using `Pydantic v2` models[cite: 1, 6].

---

## 6. RF & Signal Processing Rules (SatDump / SDR)
* **Subprocess Management:** When spawning SatDump or RTL-SDR recording processes, ALWAYS use non-blocking asynchronous sub-processes (`asyncio.create_subprocess_exec`)[cite: 1, 2].
* **Resource Cleanup:** Ensure stream pipes (`stdout`/`stderr`) are actively drained to prevent OS pipe buffer deadlocks. Always attach a `try...finally` block (or async context manager) to guarantee the SDR recording process is terminated cleanly when LOS (Loss of Signal) is reached[cite: 8].
