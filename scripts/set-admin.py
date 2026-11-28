import argparse
import getpass
import os
import re
import secrets
import tempfile
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description="Set local Yojana Mitra admin credentials.")
    parser.add_argument("--username", default="admin")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", args.username):
        parser.error("Username must contain 1–40 letters, digits, dots, hyphens or underscores.")
    password = getpass.getpass("Admin password: ")
    if not 1 <= len(password) <= 200:
        parser.error("Password must have 1 to 200 characters.")
    if password != getpass.getpass("Confirm admin password: "):
        parser.error("Passwords did not match.")

    env = ROOT / ".env"
    current = env.read_text(encoding="utf-8-sig") if env.exists() else ""
    current = re.sub(r"(?m)^[ \t]*(?:export[ \t]+)?ADMIN_(?:USERNAME|PASSWORD_HASH)[ \t]*=.*(?:\n|$)", "", current)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    updated = current.rstrip() + f"\nADMIN_USERNAME={args.username}\nADMIN_PASSWORD_HASH={salt.hex()}:{digest.hex()}\n"
    staging = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=ROOT, prefix=".env.admin-", delete=False) as stream:
            staging = Path(stream.name)
            stream.write(updated.lstrip("\n"))
        os.replace(staging, env)
    finally:
        if staging:
            staging.unlink(missing_ok=True)
    print(r"Admin credentials saved. Run .\scripts\start-local.ps1 -Restart, then open http://127.0.0.1:8001/admin.")


if __name__ == "__main__":
    main()
