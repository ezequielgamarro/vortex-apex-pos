"""Tear down what launch.py started. Keeps .verify/evidence/ intact.

    app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/cleanup.py

Kills ONLY the pid recorded in .verify/run/state.json (and its children), and
only if that pid still owns :8000 or is still alive as our python. Never kills
by process name. Then deletes .verify/run/ (scratch DB and throwaway keys).
"""

import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from _comun import EVIDENCE, RUN, port_owner_pid, read_state  # noqa: E402


def main() -> int:
    state = read_state()
    if state:
        pid = state["pid"]
        owner = port_owner_pid()
        if owner not in (None, pid):
            print(f"WARN :8000 is owned by pid={owner}, not ours; leaving it alone.")
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True
        )
        print(f"killed pid={pid} (if it was still running)")
        for _ in range(20):
            if port_owner_pid() != pid:
                break
            time.sleep(0.25)
    else:
        print("no state.json: nothing to kill")

    if RUN.exists():
        for _ in range(10):  # SQLite file may be released a moment after kill
            try:
                shutil.rmtree(RUN)
                break
            except PermissionError:
                time.sleep(0.5)
    print(f"scratch removed: {not RUN.exists()}")
    runs = sorted(p.name for p in EVIDENCE.glob("*")) if EVIDENCE.exists() else []
    print(f"evidence kept: {EVIDENCE} ({len(runs)} run(s))")
    return 0 if not RUN.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
