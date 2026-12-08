"""Read-only check: is the running instance OURS and worth driving?

    app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/doctor.py

Exit 0 = OK. Prints one line per check. Never changes anything.
"""

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from _comun import BASE_URL, DATA, port_owner_pid, read_state  # noqa: E402


def get(path: str):
    with urllib.request.urlopen(BASE_URL + path, timeout=5) as r:
        return r.status, r.read().decode("utf-8")


def main() -> int:
    ok = True
    state = read_state()
    if not state:
        print("FAIL state: .verify/run/state.json missing -> launch.py was not run")
        return 1
    print(f"ok   state: pid={state['pid']} started={state['started']}")

    owner = port_owner_pid()
    if owner != state["pid"]:
        print(f"FAIL port: :8000 owned by pid={owner}, not ours ({state['pid']}). Do NOT drive it.")
        return 1
    print("ok   port: :8000 owned by our launch.py")

    try:
        code, body = get("/health")
        healthy = code == 200 and json.loads(body).get("status") == "healthy"
    except Exception as exc:  # noqa: BLE001
        healthy, body = False, str(exc)
    print(("ok  " if healthy else "FAIL") + f" health: {body.strip()[:80]}")
    ok &= healthy

    db = DATA / "pos_local.db"
    print(("ok  " if db.exists() else "FAIL") + f" db: {db}")
    ok &= db.exists()

    try:
        code, body = get("/api/setup/estado")
        print(f"ok   setup/estado: {body.strip()[:120]}")
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL setup/estado: {exc}")
        ok = False

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
