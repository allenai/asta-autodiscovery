"""Select the configured credits backend.

The Asta backend and settlement live in ``autodiscovery_jobs.credits``, so the
scheduled sweep can run without the API. The backends here need the API.
"""

import os
from functools import lru_cache

from autodiscovery_jobs.credits.asta import asta_backend_from_env
from autodiscovery_jobs.credits.base import CreditsBackend

from utils.credits import credits_enabled

from .disabled import NoCreditsBackend
from .legacy import LegacyCreditsBackend

_BACKEND_NAMES = ("none", "legacy", "asta")


def _backend_name() -> str:
    name = os.environ.get("CREDITS_BACKEND", "").strip().lower()
    if not name:
        return "legacy" if credits_enabled() else "none"
    if name not in _BACKEND_NAMES:
        raise ValueError(f"CREDITS_BACKEND must be one of {_BACKEND_NAMES}, got {name!r}")
    return name


@lru_cache(maxsize=len(_BACKEND_NAMES))
def _build(name: str) -> CreditsBackend:
    if name == "asta":
        return asta_backend_from_env()
    if name == "legacy":
        return LegacyCreditsBackend()
    return NoCreditsBackend()


def get_credits_backend() -> CreditsBackend:
    return _build(_backend_name())


def backend_is_explicit() -> bool:
    """Whether ``CREDITS_BACKEND`` chose the backend, rather than ``CREDITS_ENABLED``."""
    return bool(os.environ.get("CREDITS_BACKEND", "").strip())
