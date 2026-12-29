"""Who is using the agent: the owner, the moderators and their sign-ins.

- ``manager.py``: AuthManager, which signs people in and checks every request
- ``sessions.py``: the signed-in devices
- ``moderators.py`` and ``invites.py``: the moderators' accounts, and how a new
  one chooses a password
- ``preferences.py``: how each account likes the apps
- ``limits.py``: how often someone can try
- ``passwords.py``: hashing passwords and tokens
- ``people.py``: who a request comes from and what they may do

The rest of the agent imports from here only.
"""

from .limits import RateLimiter
from .manager import AuthManager
from .passwords import (
    ONE_TIME_FILE,
    direct_proof,
    hash_password,
    is_password_hash,
    live_session,
    meeting_key,
    token_hash,
    verify_password,
    write_one_time_sign_in,
)
from .people import (
    PLAYED_BY_DEFAULT,
    Access,
    AccountError,
    AuthError,
    InviteError,
    Principal,
    has_access,
)

__all__ = [
    "ONE_TIME_FILE",
    "PLAYED_BY_DEFAULT",
    "Access",
    "AccountError",
    "AuthError",
    "AuthManager",
    "InviteError",
    "Principal",
    "RateLimiter",
    "direct_proof",
    "has_access",
    "hash_password",
    "is_password_hash",
    "live_session",
    "meeting_key",
    "token_hash",
    "verify_password",
    "write_one_time_sign_in",
]
