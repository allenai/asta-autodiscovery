"""Credentials a request can pass on to a linked service."""

from flask import Request

from .providers._bearer import extract_bearer_token


def parse_caller_credentials(request: Request) -> tuple[str | None, str | None]:
    """``(auth_token, account_id)`` a backend may use to identify an API request's caller.

    A relayed request has the upstream's shared secret as its bearer. Use the
    caller's account ID when the upstream supplies it.
    """
    user = getattr(request, "auth_user", None)
    if user is not None and user.relayed:
        return None, user.account_id
    if user is None or user.provider != "auth0":
        return None, None
    return extract_bearer_token(request), None
