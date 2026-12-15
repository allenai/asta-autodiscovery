"""Select the configured credits backend, or the backend a run was submitted under."""

import os
from functools import lru_cache

from autodiscovery_jobs.run_details import RunCreditsMetadata

from utils.credits import credits_enabled

from .asta import DEFAULT_RESERVATION_TTL_SECONDS, AstaCreditsBackend
from .base import CreditsBackend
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
        url = os.environ.get("ASTA_CREDITS_URL", "").strip()
        token = os.environ.get("ASTA_CREDITS_TOKEN", "").strip()
        if not url or not token:
            raise ValueError(
                "The asta credits backend requires ASTA_CREDITS_URL and ASTA_CREDITS_TOKEN"
            )
        ttl = int(
            os.environ.get("ASTA_CREDITS_RESERVATION_TTL_SECONDS", DEFAULT_RESERVATION_TTL_SECONDS)
        )
        if ttl <= 0:
            raise ValueError("ASTA_CREDITS_RESERVATION_TTL_SECONDS must be positive")

        live_url = os.environ.get("ASTA_CREDITS_LIVE_URL", "").strip()
        return AstaCreditsBackend(
            nora_base_url=os.environ.get("ASTA_BASE_URL", "https://asta.allen.ai"),
            credits_base_url=url,
            service_token=token,
            reservation_ttl_seconds=ttl,
            more_credits_url=os.environ.get("ASTA_MORE_CREDITS_URL") or None,
            # A URL overrides the one derived from ASTA_BASE_URL; "none" turns live updates off.
            live_updates_url=live_url if live_url.lower() != "none" else None,
            live_updates=live_url.lower() != "none",
        )
    if name == "legacy":
        return LegacyCreditsBackend()
    return NoCreditsBackend()


def get_credits_backend() -> CreditsBackend:
    return _build(_backend_name())


def backend_for_run(run_metadata: RunCreditsMetadata) -> CreditsBackend:
    """The backend that holds a run's credits — the one active when it was submitted.

    Lets in-flight runs finish on the old credits across the cutover flip.
    """
    name = run_metadata.get("credits_backend")
    return _build(name) if name is not None and name in _BACKEND_NAMES else get_credits_backend()
