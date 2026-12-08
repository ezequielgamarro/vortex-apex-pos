"""Shared paths and helpers for the verify-pos scripts (verification scaffolding).

Everything a verification run creates lives under <repo>/.verify/ (git-ignored):
  .verify/run/                 scratch instance: data dir, throwaway keys, state, log
  .verify/evidence/<stamp>/    proof artifacts; survive cleanup
"""

import json
import socket
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
VERIFY = REPO / ".verify"
RUN = VERIFY / "run"
DATA = RUN / "data"
STATE = RUN / "state.json"
PRIVATE_KEY = RUN / "verify_private.pem"
PUBLIC_KEY = RUN / "verify_public.pem"
LOG = VERIFY / "launch.log"  # outside RUN: launch.py wipes RUN on start
EVIDENCE = VERIFY / "evidence"

# frontend/services/config.js hard-codes http://127.0.0.1:8000/api, so the
# verification instance MUST own this port. Only one instance can exist.
HOST = "127.0.0.1"
PORT = 8000
BASE_URL = f"http://{HOST}:{PORT}"


def port_in_use() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def port_owner_pid() -> int | None:
    """PID listening on 127.0.0.1:8000 (Windows netstat), or None."""
    out = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True
    ).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{PORT}"):
            return int(parts[4])
    return None


def read_state() -> dict | None:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
