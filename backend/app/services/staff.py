"""Named staff accounts and sign-in tokens for the admin console.

STAFF_ACCOUNTS is a JSON object: {"dana": {"role": "navigator", "password": "<hash>"}}.
Create a hash with scripts/hash_staff_password.py. Without STAFF_ACCOUNTS, the shared
ADMIN_API_KEY still works as the password, but handoffs stay off.

Roles: "admin" sees everything; "navigator" sees handoffs only.
"""

import base64
import hashlib
import hmac
import json
import os
import time

ROLES = ("admin", "navigator")
SHARED_ADMIN = "shared-admin"
TOKEN_SECONDS = 8 * 60 * 60


def accounts() -> dict:
    raw = os.environ.get("STAFF_ACCOUNTS", "").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    for name, account in data.items():
        if account.get("role") not in ROLES or not account.get("password", "").startswith("scrypt$"):
            raise ValueError(f"STAFF_ACCOUNTS: '{name}' needs a role and a hashed password")
        if name == SHARED_ADMIN:
            raise ValueError(f"STAFF_ACCOUNTS: '{SHARED_ADMIN}' is reserved")
    return data


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


_UNKNOWN_USER_HASH = hash_password("no such user", b"\0" * 16)


def check_login(username: str, password: str) -> str | None:
    """Return the staff name if the sign-in is right, else None."""
    staff = accounts()
    if not staff:
        key = os.environ.get("ADMIN_API_KEY", "")
        return SHARED_ADMIN if key and same(password, key) else None
    # Hash even for unknown names so timing doesn't reveal which names exist.
    stored = staff.get(username, {}).get("password", _UNKNOWN_USER_HASH)
    salt = bytes.fromhex(stored.split("$")[1])
    correct = same(hash_password(password, salt), stored)
    return username if correct and username in staff else None


def role_of(name: str) -> str | None:
    staff = accounts()
    if not staff:
        return "admin" if name == SHARED_ADMIN else None
    return staff.get(name, {}).get("role")


def _sign(payload: str, name: str) -> str:
    # The password hash is part of the key, so changing a password ends old sessions.
    secret = os.environ.get("SESSION_SECRET", "") + os.environ.get("ADMIN_API_KEY", "")
    if not secret:
        raise RuntimeError("SESSION_SECRET is required for staff sign-in")
    credential = accounts().get(name, {}).get("password", "")
    key = f"staff-token:{secret}:{credential}".encode()
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def make_token(name: str, now: float | None = None) -> str:
    body = json.dumps({"name": name, "exp": int((now or time.time()) + TOKEN_SECONDS)})
    payload = base64.urlsafe_b64encode(body.encode()).decode()
    return f"{payload}.{_sign(payload, name)}"


def read_token(token: str) -> str | None:
    """Return the staff name for a valid, unexpired token of an existing account."""
    try:
        payload, signature = token.split(".")
        body = json.loads(base64.urlsafe_b64decode(payload))
        name = body["name"]
        if not same(signature, _sign(payload, name)) or body["exp"] < time.time():
            return None
    except (ValueError, KeyError, TypeError, RuntimeError):
        return None
    return name if role_of(name) else None
