#!/bin/bash
set -eu
cd /srv/backend
# The router sees no app credentials. Its port stays inside the container.
env -i PATH="$PATH" osrm-routed --algorithm mld --ip 127.0.0.1 --port 5005 --threads 1 --verbosity WARNING /graph/noida.osrm &
router=$!
web=""
cleanup() {
    kill "$router" ${web:+"$web"} 2>/dev/null || true
    wait || true
}
trap cleanup EXIT
trap 'exit 0' TERM INT
/venv/bin/python - <<'PY'
import time, httpx
with httpx.Client(timeout=2,trust_env=False) as client:
    for _ in range(60):
        try:
            r=client.get("http://127.0.0.1:5005/route/v1/driving/77.408515,28.508028;77.34028,28.54222?overview=false")
            if r.json().get("code")=="Ok":
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Private router unavailable")
PY
/venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" --workers 1 --no-access-log --no-proxy-headers &
web=$!
wait -n "$web" "$router"
exit 1
