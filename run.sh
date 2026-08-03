#!/usr/bin/env bash
#
# Dhritvan Ground Station — one-shot local launcher.
# Starts the Server (FastAPI), the Worker daemon (mock hardware), and the
# SvelteKit dashboard, seeds a demo pass, and streams all logs to this terminal.
# Press Ctrl-C to stop everything.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
PYTHON="$VENV/bin/python"
KEY="${DHRITVAN_WORKER_API_KEY:-demo-shared-worker-key}"

# ---------------------------------------------------------------- clean shutdown
cleanup() {
  trap - EXIT INT TERM
  echo
  echo "[shutdown] stopping all services…"
  kill 0 2>/dev/null || true   # signal the whole process group (server/worker/dashboard)
}
trap cleanup EXIT INT TERM

# ------------------------------------------------------------------ python setup
if [ ! -x "$PYTHON" ]; then
  echo "[setup] creating virtualenv (.venv)…"
  python3 -m venv "$VENV"
fi
echo "[setup] installing server + worker dependencies…"
"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q -r "$ROOT/server/requirements.txt" -r "$ROOT/worker/requirements.txt"

mkdir -p "$ROOT/data" "$ROOT/data/tle" "$ROOT/data/recordings" "$ROOT/logs"

# ------------------------------------------------------------- server env (DHRITVAN_)
export DHRITVAN_ENVIRONMENT=development
export DHRITVAN_LOG_LEVEL=INFO
export DHRITVAN_DATABASE_URL="sqlite+aiosqlite:///$ROOT/data/dhritvan.db"
export DHRITVAN_TLE_CACHE_DIR="$ROOT/data/tle"
export DHRITVAN_STATION_LATITUDE=13.394944       # SJCIT / Dhritvan Space Lab
export DHRITVAN_STATION_LONGITUDE=77.729444
export DHRITVAN_STATION_ELEVATION_M=915
export DHRITVAN_BOOTSTRAP_ADMIN_USERNAME=admin
# No password set -> the server generates a random one on first run and writes
# it (mode 600) to the file below. Log in with it, then change it in the UI.
export DHRITVAN_ADMIN_LOGIN_FILE="$ROOT/admin.login"
export DHRITVAN_GUARD_BAND_SECONDS=60
export DHRITVAN_WORKER_API_KEY="$KEY"

# --------------------------------------------------------------------- 1. server
echo "[server] starting on http://localhost:8000 …"
( cd "$ROOT/server" && exec "$VENV/bin/uvicorn" src.main:app --host 0.0.0.0 --port 8000 \
    --no-access-log --log-level warning ) &

# ----------------------------------------------------------- 2. wait for health
"$PYTHON" - <<'PY'
import time, urllib.request
for _ in range(120):
    try:
        with urllib.request.urlopen("http://localhost:8000/health", timeout=1) as r:
            if r.status == 200:
                print("[server] healthy"); break
    except Exception:
        time.sleep(0.5)
else:
    raise SystemExit("[server] did not become healthy in time")
PY

# --------------------------------------------------- 3. seed demo passes (best-effort)
"$PYTHON" - <<'PY'
import datetime, json, os, urllib.parse, urllib.request
BASE = "http://localhost:8000"
ISS = {
    "name": "ISS (ZARYA)",
    "line1": "1 25544U 98067A   26191.66969573  .00005249  00000+0  10345-3 0  9995",
    "line2": "2 25544  51.6301 183.8741 0006684 279.9238  80.0995 15.48970863575395",
}

def post(path, data, headers):
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def read_admin_credentials():
    creds = {}
    with open(os.environ["DHRITVAN_ADMIN_LOGIN_FILE"], encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("username:"):
                creds["u"] = line.split(":", 1)[1].strip()
            elif line.startswith("password:"):
                creds["p"] = line.split(":", 1)[1].strip()
    return creds

try:
    creds = read_admin_credentials()
    tok = post(
        "/api/auth/login",
        urllib.parse.urlencode({"username": creds["u"], "password": creds["p"]}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"},
    )["access_token"]
    auth = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
    now = datetime.datetime.now(datetime.UTC)

    # (a) explicit near-future window so the worker fires a tracking job within ~75s
    demo = post("/api/passes/book", json.dumps({
        "norad_id": 25544, "tle": ISS,
        "requested_aos": (now + datetime.timedelta(seconds=75)).isoformat(),
        "requested_los": (now + datetime.timedelta(minutes=6)).isoformat(),
    }).encode(), auth)
    print(f"[demo] booked immediate pass #{demo['id']} ({demo['satellite_name']}) "
          f"status={demo['status']} aos={demo['aos']}")

    # (b) auto-predict the next real ISS pass (fetches a fresh TLE from Celestrak)
    try:
        pred = post("/api/passes/book", json.dumps({"norad_id": 25544}).encode(), auth)
        print(f"[demo] booked next predicted pass #{pred['id']} aos={pred['aos']} "
              f"max_el={pred['max_elevation_deg']}")
    except Exception as e:
        print(f"[demo] predicted booking skipped ({e})")
except Exception as e:
    print(f"[demo] seeding skipped: {e}")
PY

# --------------------------------------------------------- 4. worker (DHRITVAN_WORKER_)
echo "[worker] starting (mock rotor + mock SDR)…"
export DHRITVAN_WORKER_WORKER_API_KEY="$KEY"
export DHRITVAN_WORKER_SERVER_BASE_URL="http://localhost:8000"
export DHRITVAN_WORKER_ROTOR_USE_MOCK=true
export DHRITVAN_WORKER_SDR_USE_MOCK=true
export DHRITVAN_WORKER_SYNC_INTERVAL_SECONDS=20
export DHRITVAN_WORKER_LOG_LEVEL=INFO
export DHRITVAN_WORKER_CACHE_PATH="$ROOT/data/worker_cache.db"
export DHRITVAN_WORKER_RECORDING_OUTPUT_DIR="$ROOT/data/recordings"
( cd "$ROOT/worker" && exec "$PYTHON" -m src.main ) &

# --------------------------------------------------------------- 5. dashboard (SvelteKit)
DASH="(skipped — npm not found)"
if command -v npm >/dev/null 2>&1; then
  echo "[dashboard] preparing frontend on http://localhost:5173 …"
  (
    cd "$ROOT/frontend"
    [ -d node_modules ] || npm install --silent
    DHRITVAN_SERVER_URL="http://localhost:8000" exec npm run dev -- --host
  ) &
  DASH="http://localhost:5173"
fi

cat <<EOF

──────────────────────────────────────────────────────────────
  🛰️  Dhritvan Ground Station is running
    Dashboard : $DASH
    Login     : credentials are in  $ROOT/admin.login
                (random password — change it in the UI after first login)
    API docs  : http://localhost:8000/docs
    Server    : http://localhost:8000/health
  A demo ISS pass was booked ~75s out — watch the [worker] logs
  sync it, schedule it, drive the mock rotor, and park.
  Press Ctrl-C to stop everything.
──────────────────────────────────────────────────────────────
EOF

wait
