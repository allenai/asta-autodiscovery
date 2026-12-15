"""Requests relayed by a trusted upstream (an authenticating proxy or gateway).

The upstream sends AUTH_TRUSTED_HEADER_SECRET as its bearer and names the user
in a header from AUTH_TRUSTED_HEADER_USER (``header[=prefix],...``, default
X-Forwarded-User). It may also name the caller's account in a linked service in
the header AUTH_TRUSTED_HEADER_ACCOUNT. Those headers are trusted only alongside
the secret. Callers hold no permissions. See docs/authentication.md.
"""

from __future__ import annotations

import hmac
import os
import re
from collections.abc import Sequence

from ..base import AuthConfigError, AuthProvider, InvalidCredentialsError
from ..models import AuthenticatedUser

DEFAULT_USER_HEADER = "X-Forwarded-User"

# User ids become storage prefixes (users/{sub}/), so must be one path segment.
_SAFE_ID = re.compile(r"^[A-Za-z0-9|_.@:+-]+$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]+$")


def parse_user_headers(spec: str) -> list[tuple[str, str]]:
    """Parse ``header[=prefix],...`` into (header, prefix) pairs."""
    pairs = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        header, _, prefix = item.partition("=")
        header = header.strip()
        if not _HEADER_NAME.match(header):
            raise AuthConfigError(f"AUTH_TRUSTED_HEADER_USER: '{header}' is not a header name")
        pairs.append((header, prefix.strip()))
    if not pairs:
        raise AuthConfigError("AUTH_TRUSTED_HEADER_USER names no header")
    if len({h.lower() for h, _ in pairs}) != len(pairs):
        raise AuthConfigError("AUTH_TRUSTED_HEADER_USER names a header twice")
    return pairs


class TrustedHeaderProvider(AuthProvider):
    name = "trusted_header"
    interactive = False

    def __init__(
        self,
        secret: str,
        user_headers: Sequence[tuple[str, str]],
        account_header: str | None = None,
    ):
        if not secret:
            raise AuthConfigError("the trusted_header provider requires AUTH_TRUSTED_HEADER_SECRET")
        if account_header and not _HEADER_NAME.match(account_header):
            raise AuthConfigError(
                f"AUTH_TRUSTED_HEADER_ACCOUNT: '{account_header}' is not a header name"
            )
        self._secret = secret.encode()
        self._user_headers = list(user_headers)
        self._account_header = account_header or None

    @classmethod
    def from_env(cls) -> TrustedHeaderProvider:
        return cls(
            secret=os.environ.get("AUTH_TRUSTED_HEADER_SECRET", "").strip(),
            user_headers=parse_user_headers(
                os.environ.get("AUTH_TRUSTED_HEADER_USER", DEFAULT_USER_HEADER)
            ),
            account_header=os.environ.get("AUTH_TRUSTED_HEADER_ACCOUNT", "").strip() or None,
        )

    def recognizes(self, request) -> bool:
        parts = (request.headers.get("Authorization") or "").split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return hmac.compare_digest(parts[1].encode(), self._secret)

    def authenticate(self, request) -> AuthenticatedUser:
        if not self.recognizes(request):
            raise InvalidCredentialsError("Not the trusted upstream's secret")

        named = [
            (prefix, value)
            for header, prefix in self._user_headers
            if (value := (request.headers.get(header) or "").strip())
        ]
        if not named:
            raise InvalidCredentialsError("the request names no user")
        if len(named) > 1:
            raise InvalidCredentialsError("the request names more than one user")

        prefix, value = named[0]
        sub = f"{prefix}{value}"
        if not _SAFE_ID.match(sub):
            raise InvalidCredentialsError("the request names a user id this API can't store")

        # Optional: an upstream that can't name the account (or names it oddly) still
        # gets the request through; only what needs the account refuses it.
        account_id = None
        if self._account_header:
            value = (request.headers.get(self._account_header) or "").strip()
            account_id = value if _SAFE_ID.match(value) else None
        return AuthenticatedUser(sub=sub, relayed=True, account_id=account_id)
