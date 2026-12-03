"""Password hashing (scrypt), JWT, Fernet field encryption, lockout, key handling.
Passwords, tokens and keys are never logged or printed."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt

from . import config, db

try:
    from cryptography.fernet import Fernet, InvalidToken
    CRYPTO_AVAILABLE = True
except Exception:  # not installed / no wheel
    CRYPTO_AVAILABLE = False

CRYPTO_MESSAGE = ("The 'cryptography' package is not installed, so field encryption is "
                  "unavailable. Run: pip install --only-binary=:all: cryptography "
                  "(if no Python 3.14 wheel exists, use a Python 3.12/3.13 venv).")
_SCRYPT_MAXMEM = 64 * 1024 * 1024
_KEYS_READY = False
_DUMMY_HASH = None


class AuthError(Exception):
    pass


class SecurityError(Exception):
    pass


# ------------------------------------------------------------------ keys
def _write_env_values(values: dict) -> None:
    path = config.ENV_PATH
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    remaining, out = dict(values), []
    for line in lines:
        name = line.split("=", 1)[0].strip()
        if "=" in line and name in remaining:
            out.append(f"{name}={remaining.pop(name)}")
        else:
            out.append(line)
    out.extend(f"{k}={v}" for k, v in remaining.items())
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def ensure_env_keys() -> None:
    """Load keys from the environment; generate dev keys into .env on first run."""
    global _KEYS_READY
    if _KEYS_READY:
        return
    new = {}
    if not os.environ.get("JWT_SECRET"):
        new["JWT_SECRET"] = secrets.token_urlsafe(48)
    if CRYPTO_AVAILABLE and not os.environ.get("FERNET_KEY"):
        new["FERNET_KEY"] = Fernet.generate_key().decode()
    if new and os.environ.get("APP_ENV", "").strip().lower() == "production":
        raise RuntimeError("APP_ENV=production but these secrets are not set in the environment: "
                           + ", ".join(sorted(new)) + ". Generate them with: python scripts/gen_secrets.py")
    if new:
        _write_env_values(new)
        os.environ.update(new)
        print("[security] Generated DEV key(s) and saved them to .env (values not shown): "
              + ", ".join(sorted(new)))
    _KEYS_READY = True


# ------------------------------------------------------------------ passwords
def password_problem(pw) -> str | None:
    if not isinstance(pw, str) or len(pw) < 8:
        return "password must be at least 8 characters"
    if len(pw) > 128:
        return "password must be at most 128 characters"
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "password must contain at least one letter and one digit"
    return None


def hash_password(password: str) -> str:
    salt = os.urandom(16)  # per-user random salt
    n, r, p = config.SCRYPT_N, config.SCRYPT_R, config.SCRYPT_P
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                        maxmem=_SCRYPT_MAXMEM, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                            n=int(n), r=int(r), p=int(p), maxmem=_SCRYPT_MAXMEM, dklen=32)
        return hmac.compare_digest(dk, bytes.fromhex(hash_hex))
    except (ValueError, TypeError):
        return False


def dummy_hash() -> str:
    """Used for unknown usernames so timing does not reveal whether a user exists."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-1")
    return _DUMMY_HASH


def constant_time_equal(a, b) -> bool:
    a = a.encode("utf-8") if isinstance(a, str) else a
    b = b.encode("utf-8") if isinstance(b, str) else b
    return hmac.compare_digest(a, b)


# ------------------------------------------------------------------ JWT
def create_access_token(user_id: int, username: str, role: str) -> str:
    ensure_env_keys()
    now = datetime.now(timezone.utc)
    payload = {"sub": username, "uid": user_id, "role": role, "iss": config.JWT_ISSUER,
               "iat": now, "exp": now + timedelta(minutes=config.JWT_EXPIRY_MINUTES),
               "jti": uuid.uuid4().hex}
    return jwt.encode(payload, os.environ["JWT_SECRET"], algorithm=config.JWT_ALGORITHM)


def verify_token(token: str) -> dict:
    ensure_env_keys()
    try:
        return jwt.decode(token, os.environ["JWT_SECRET"], algorithms=[config.JWT_ALGORITHM],
                          issuer=config.JWT_ISSUER,
                          options={"require": ["exp", "iat", "sub", "uid"]})
    except jwt.PyJWTError:
        raise AuthError("invalid or expired token")


# ------------------------------------------------------------------ field encryption
def _fernet():
    if not CRYPTO_AVAILABLE:
        raise SecurityError(CRYPTO_MESSAGE)
    ensure_env_keys()
    return Fernet(os.environ["FERNET_KEY"].encode())


def encrypt_field(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_field(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise SecurityError("stored value could not be decrypted (wrong key?)")


def mask_account(number: str) -> str:
    return "*" * max(len(number) - 4, 0) + number[-4:]


# ------------------------------------------------------------------ lockout
def lock_seconds_remaining(user_row) -> int:
    return max(0, int(user_row["locked_until"] - time.time()))


def record_failed_login(conn, user_id: int) -> bool:
    """Count a failure; lock the account after LOGIN_MAX_FAILURES. Returns True if now locked."""
    with db.transaction(conn):
        n = conn.execute("SELECT failed_attempts FROM users WHERE id=?",
                         (user_id,)).fetchone()["failed_attempts"] + 1
        if n >= config.LOGIN_MAX_FAILURES:
            conn.execute("UPDATE users SET failed_attempts=0, locked_until=? WHERE id=?",
                         (time.time() + config.LOCKOUT_SECONDS, user_id))
            return True
        conn.execute("UPDATE users SET failed_attempts=? WHERE id=?", (n, user_id))
    return False


def clear_failed_logins(conn, user_id: int) -> None:
    conn.execute("UPDATE users SET failed_attempts=0, locked_until=0 WHERE id=?", (user_id,))