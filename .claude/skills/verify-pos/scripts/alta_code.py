"""Print a signup (alta) code for the RUNNING verification instance.

    app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/alta_code.py [--rubro general]

Reads the huella from GET /api/setup/estado (the same value setup.html shows)
and signs it with the throwaway key that launch.py generated. Only valid
against the verification instance; useless against a real install.
"""

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from _comun import BASE_URL, PRIVATE_KEY, REPO  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rubro", default="general")
    args = ap.parse_args()

    with urllib.request.urlopen(BASE_URL + "/api/setup/estado", timeout=5) as r:
        estado = json.loads(r.read())
    if not estado.get("necesita_setup"):
        print("ABORT: instance is already set up (a user exists).", file=sys.stderr)
        return 2

    from cryptography.hazmat.primitives import serialization

    sys.path.insert(0, str(REPO))
    from app.services.licencia_firma import firmar_alta

    priv = serialization.load_pem_private_key(PRIVATE_KEY.read_bytes(), password=None)
    print(firmar_alta(priv, estado["huella"], rubro=args.rubro))
    return 0


if __name__ == "__main__":
    sys.exit(main())
