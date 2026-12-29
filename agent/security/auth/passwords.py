"""Password hashes, sign-in tokens and the proofs made from them."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

from .people import AccountError

# OWASP's Password Storage Cheat Sheet figure for PBKDF2-HMAC-SHA256, the
# hash used before scrypt. A hash records how it was made, so older hashes
# keep working and are re-made with scrypt the next time that person signs in
# (needs_rehash).
OWASP_PBKDF2_SHA256_ROUNDS = 600_000
# scrypt with one of OWASP's listed settings (N=2^15, r=8, p=3): 32 MiB and
# about 0.23 s on the 4-core test machine, so well under a second on a weak
# mini PC (docs/security.md).
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 3
TOKEN_BYTES = 32


# ----------------------------------------------------------------------
# password hashing
# ----------------------------------------------------------------------
def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=128 * n * r + 2**25, dklen=32
    )


def hash_password(password: str, salt: bytes | None = None, rounds: int | None = None) -> str:
    """A self-describing hash: scrypt$N$r$p$salt$hash, or with ``rounds``
    the older pbkdf2_sha256$rounds$salt$hash (kept for tests and old
    installs)."""
    if len(password) < 10:
        raise ValueError("The password needs at least 10 characters.")
    salt = salt or secrets.token_bytes(16)
    b64 = base64.b64encode
    if rounds:
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
        return "$".join(["pbkdf2_sha256", str(rounds), b64(salt).decode(), b64(derived).decode()])
    derived = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return "$".join(
        [
            "scrypt",
            str(SCRYPT_N),
            str(SCRYPT_R),
            str(SCRYPT_P),
            b64(salt).decode(),
            b64(derived).decode(),
        ]
    )


def is_password_hash(value: str) -> bool:
    return (value or "").startswith(("pbkdf2_sha256$", "scrypt$"))


def verify_password(password: str, encoded: str) -> bool:
    try:
        parts = encoded.split("$")
        given = password.encode("utf-8")
        if parts[0] == "pbkdf2_sha256" and len(parts) == 4:
            derived = hashlib.pbkdf2_hmac(
                "sha256", given, base64.b64decode(parts[2]), int(parts[1])
            )
        elif parts[0] == "scrypt" and len(parts) == 6:
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            # A hash from another PC never makes this one use huge memory.
            if n > 2**17 or r > 16 or p > 16:
                return False
            derived = _scrypt(password, base64.b64decode(parts[4]), n, r, p)
            parts = [parts[0], "", "", parts[5]]
        else:
            return False
        return hmac.compare_digest(derived, base64.b64decode(parts[3]))
    except (ValueError, TypeError, AttributeError, MemoryError):
        return False


def needs_rehash(encoded: str) -> bool:
    """True for a valid older hash: PBKDF2, or scrypt with a smaller N."""
    try:
        parts = encoded.split("$")
        if parts[0] == "pbkdf2_sha256" and len(parts) == 4:
            return int(parts[1]) > 0
        return parts[0] == "scrypt" and len(parts) == 6 and int(parts[1]) < SCRYPT_N
    except (ValueError, AttributeError):
        return False


def live_session(alias: str = "") -> str:
    """The SQL test for a sign-in still in force (one parameter, now): not
    yet expired, or a phone's, which lasts until it is signed out."""
    return f"({alias}expires_at > ? OR {alias}until_signed_out = 1)"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def direct_proof(digest: str, offer: str) -> str:
    """What an app adds to its WebRTC offer to be offered direct candidates:
    HMAC-SHA256 keyed with its token hash, over the offer's hash."""
    message = "commandblock-direct-v1\n" + hashlib.sha256(offer.encode()).hexdigest()
    return hmac.new(digest.encode(), message.encode(), hashlib.sha256).hexdigest()


def meeting_key(digest: str) -> str:
    """The app key an app sends the meeting point to be let in: an HMAC of
    its own digest (a sign-in's token hash, an invite's, another PC's sync
    key hash or a pairing key), so the meeting point never holds the digest
    and the app never sends it. The agent lists the SHA-256 of each one it
    accepts (see MeetingPoint)."""
    return hmac.new(digest.encode(), b"commandblock-meeting-v1", hashlib.sha256).hexdigest()


# The installer's "Open Command Block": signs the desktop app in as the
# owner once, from this PC only, within 10 minutes. Only the code's hash and
# expiry are kept, in the agent's data folder.
ONE_TIME_FILE = "one-time-sign-in.json"
ONE_TIME_SECONDS = 10 * 60
ONE_TIME_GONE = (
    "This sign-in from the installer has run out or was used. Sign in with your password."
)


def write_one_time_sign_in(data_dir: Path) -> str:
    code = secrets.token_urlsafe(TOKEN_BYTES)
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / ONE_TIME_FILE).write_text(
        json.dumps({"hash": token_hash(code), "expires_at": time.time() + ONE_TIME_SECONDS}),
        encoding="utf-8",
    )
    return code


_DUMMY: list[str] = []


def dummy_hash() -> str:
    """Verified against when a username is unknown, so a wrong name takes as
    long as a wrong password and the timing doesn't say which names exist."""
    if not _DUMMY:
        _DUMMY.append(hash_password(secrets.token_urlsafe(16)))
    return _DUMMY[0]


def check_new_password(password: str) -> str:
    if len(password or "") < 10:
        raise AccountError("The password needs at least 10 characters.")
    if len(password) > 256:
        raise AccountError("That password is too long.")
    return password
