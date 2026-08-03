# Server Module Focus: High-Computation API & Core Logic

You are operating inside the **Server** context. This codebase handles the heavy calculations, database state, business rules, and user interaction.

## 🛠 Technology Stack
- **Framework:** FastAPI (Asynchronous REST API)
- **Database / ORM:** SQLModel or SQLAlchemy + Alembic migrations
- **Orbital Mechanics:** Skyfield (TLE loading and observer event modeling)

## 📌 Implementation Rules
1. **Pass Preemption & Conflict Logic:**
   - Implement the `detect_overlap.py` refactor here.
   - Admin-scheduled passes take highest priority and must silently overwrite or compress overlapping regular user passes.
   - Enforce a 60-second guard band between consecutive passes to give hardware time to reset.
2. **Role-Based Access Control (RBAC):**
   - Regular users can request passes (`status = PENDING_APPROVAL`).
   - Admins can authorize, reject, or schedule passes directly (`status = APPROVED`).
   - The sync API endpoint must *only* serve passes marked `APPROVED`.
3. **Worker Sync Architecture:**
   - Expose a minimal, high-efficiency endpoint (e.g., `GET /api/worker/sync`) that delivers a lightweight JSON array containing pre-calculated tracking paths, times, and raw TLE blocks.
