"""Start an ISOLATED POS backend (FastAPI + static UI) for verification.

    app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/launch.py

Run it in the background (it blocks while the server runs). It:
  1. Refuses to start if 127.0.0.1:8000 is taken (the user's installed POS or a
     previous run): never double-drive a shared instance.
  2. Wipes and recreates .verify/run/ (scratch only; evidence is elsewhere).
  3. Generates a THROWAWAY Ed25519 key pair and points the app's public-key
     path at it, so a signup code can be signed without the vendor's real
     private key (same trick as tests/test_setup_alta.py). Scaffolding only:
     the real app/licencia_public.key is never touched.
  4. Sets USER_DATA_DIR=.verify/run/data so pos_local.db, the demo-install
     file and the secret key are created there, never in the repo's
     pos_local.db or %APPDATA%.
  5. Serves on http://127.0.0.1:8000 and writes .verify/run/state.json.
"""

import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from _comun import DATA, HOST, LOG, PORT, PRIVATE_KEY, PUBLIC_KEY, REPO, RUN, STATE, port_in_use  # noqa: E402


def main() -> int:
    if port_in_use():
        print(
            f"ABORT: {HOST}:{PORT} is already in use. Close the installed POS "
            "or run cleanup.py first. Not starting a second instance.",
            file=sys.stderr,
        )
        return 2

    if RUN.exists():
        shutil.rmtree(RUN)
    DATA.mkdir(parents=True)

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    priv = Ed25519PrivateKey.generate()
    PRIVATE_KEY.write_bytes(
        priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    PUBLIC_KEY.write_bytes(
        priv.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )

    # Isolated environment BEFORE importing the app (config/database read it).
    os.environ["USER_DATA_DIR"] = str(DATA)
    for var in ("SECRET_KEY", "ADMIN_PASSWORD", "ADMIN_EMAIL", "ENV", "CORS_ORIGINS"):
        os.environ.pop(var, None)
    sys.path.insert(0, str(REPO))
    os.chdir(REPO)

    from app.services import licencia_firma

    licencia_firma.RUTA_PUBLICA_DEFECTO = PUBLIC_KEY

    STATE.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "port": PORT,
                "data_dir": str(DATA),
                "log": str(LOG),
                "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"verify-pos: pid={os.getpid()} data={DATA}", flush=True)

    import uvicorn
    from app.main import app

    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
