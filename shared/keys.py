"""Team API keys. We store only the hash, so a leaked database does not leak keys."""

import hashlib
import secrets


def new_key() -> str:
    return "tmt_" + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    # A fast hash is safe here because the key is long and random, unlike a password.
    return hashlib.sha256(key.encode()).hexdigest()
