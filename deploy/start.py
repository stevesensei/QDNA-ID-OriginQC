"""Initialize an empty data mount or validate an existing signing identity."""

import os
from pathlib import Path
import secrets
import sys

from crypto import load_hmac_key, load_or_create_rsa_from_env, public_key_fingerprint_sha256


def main():
    os.umask(0o077)
    if not os.environ.get("QC_API", "").strip():
        raise SystemExit("Missing QC_API.")
    keys = Path("qdna_keys")
    keys.mkdir(exist_ok=True)
    hmac = keys / "hmac.key"
    private = keys / "qdna_rsa_priv.pem"
    public = keys / "qdna_rsa_pub.pem"
    if not all(p.is_file() for p in (private, public, hmac)):
        if any(keys.iterdir()) or any(Path("qdna_sessions").glob("*/*_sign.json")):
            raise SystemExit("Incomplete signing keys. Restore qdna_keys before starting.")
        with hmac.open("x", encoding="utf-8") as file:
            file.write(secrets.token_hex(32))
    load_hmac_key()
    priv, pub, _ = load_or_create_rsa_from_env()
    if public_key_fingerprint_sha256(priv.public_key()) != public_key_fingerprint_sha256(pub):
        raise SystemExit("RSA keys do not match. Restore the original pair.")
    for directory in ("qdna_jobs", "qdna_sessions"):
        Path(directory).mkdir(exist_ok=True)
        if not os.access(directory, os.W_OK | os.X_OK):
            raise SystemExit(f"Check mount permissions for {directory}.")
    os.execv(sys.executable, [sys.executable, "-m", "streamlit", "run", "/app/app.py",
                              "--server.address=0.0.0.0", "--server.port=8501",
                              "--server.headless=true", "--server.fileWatcherType=none"])


if __name__ == "__main__":
    main()
