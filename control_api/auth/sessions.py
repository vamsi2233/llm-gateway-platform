"""Login for the admin pages. There is one account, and its password comes from the settings.

A session is a text such as "1798000000.5f2a...": the time it ends, and a signature of that time. Only someone who
knows the password can make the signature. So nothing is stored, and a new password ends all sessions.
"""

import hashlib
import hmac
import time

VALID_SECONDS = 12 * 3600


class Sessions:
    def __init__(self, password: str):
        self._password = password

    def is_password(self, given: str) -> bool:
        """Without a password in the settings, nobody can log in."""
        # compare_digest takes the same time for every wrong password, so the time gives no hints.
        return bool(self._password) and hmac.compare_digest(given.encode(), self._password.encode())

    def create(self) -> str:
        ends_at = str(int(time.time()) + VALID_SECONDS)
        return f"{ends_at}.{self._sign(ends_at)}"

    def is_valid(self, session: str) -> bool:
        ends_at, _, signature = session.partition(".")
        is_ours = bool(self._password) and hmac.compare_digest(signature.encode(), self._sign(ends_at).encode())
        return is_ours and int(ends_at) > time.time()

    def _sign(self, text: str) -> str:
        return hmac.new(self._password.encode(), text.encode(), hashlib.sha256).hexdigest()
