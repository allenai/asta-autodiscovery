"""Pluggable credits backends.

Every credit touchpoint in the API (submission check, run settlement, balance
display) goes through :func:`get_credits_backend`, selected by ``CREDITS_BACKEND``:

- ``none``   — no per-user credits; only the per-run experiment limit applies.
- ``legacy`` — AutoDiscovery's own GCS-derived credits (``utils.credits``).
- ``asta``   — Ai2's hosted Asta credits service (shared ``general`` pool).

Third-party operators can use ``none``/``legacy`` without knowing anything about
Asta; all Asta-specific identity and billing logic lives in
:class:`AstaCreditsBackend`. When ``CREDITS_BACKEND`` is unset, the older
``CREDITS_ENABLED`` switch picks ``legacy`` or ``none``.
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import requests

logger = logging.getLogger(__name__)

# Asta pricing: 10 experiments per credit, rounded half up per run, so 1–4 are free.
EXPERIMENTS_PER_ASTA_CREDIT = 10


def asta_credits_for_experiments(n_experiments: int) -> int:
    """Asta credits charged for ``n_experiments`` (integer half-up; not ``round()``)."""
    if n_experiments <= 0:
        return 0
    half = EXPERIMENTS_PER_ASTA_CREDIT // 2
    return (n_experiments + half) // EXPERIMENTS_PER_ASTA_CREDIT


@dataclass(frozen=True)
class Balance:
    granted: int
    consumed: int
    pending: int
    available: int


@dataclass(frozen=True)
class Reservation:
    """What a backend persists in run_details so settlement can find it later."""

    reservation_id: str | None
    credits: int
    backend: str

    def to_metadata(self) -> dict[str, Any]:
        return {
            "credits_backend": self.backend,
            "credits_reservation_id": self.reservation_id,
            "credits_reserved": self.credits,
        }


class CreditsBackendError(Exception):
    """The backend could not be reached or rejected the request (fail closed)."""


class CreditsBackend(Protocol):
    name: str

    def balance(self, userid: str, auth_token: str | None, config: Any) -> Balance | None:
        """Balance shown to the user, or ``None`` when credits are not tracked."""

    def reserve(
        self, userid: str, runid: str, n_experiments: int, auth_token: str | None, config: Any
    ) -> Reservation | None:
        """Check and hold credits for a run. Raises ``InsufficientCreditsError``."""

    def settle(self, run_metadata: dict[str, Any], experiments_completed: int) -> None:
        """Charge for completed experiments and return the rest. Idempotent."""

    def release(self, run_metadata: dict[str, Any], reason: str) -> None:
        """Return the whole hold (submission failed before the run started)."""


class NoCreditsBackend:
    name = "none"

    def balance(self, userid, auth_token, config):
        return None

    def reserve(self, userid, runid, n_experiments, auth_token, config):
        return None

    def settle(self, run_metadata, experiments_completed):
        return None

    def release(self, run_metadata, reason):
        return None


class LegacyCreditsBackend:
    """AutoDiscovery's own credits: derived from GCS job state, nothing to settle."""

    name = "legacy"

    def balance(self, userid, auth_token, config):
        from utils.credits import get_cached_user_credits

        c = get_cached_user_credits(userid=userid, config=config)
        return Balance(c.granted, c.consumed, c.pending, c.available)

    def reserve(self, userid, runid, n_experiments, auth_token, config):
        from utils.credits import InsufficientCreditsError, get_user_credits

        c = get_user_credits(userid=userid, config=config)
        if c.available < n_experiments:
            raise InsufficientCreditsError(requested=n_experiments, available=c.available)
        # Pending experiments in GCS are the hold; there is no external reservation.
        return Reservation(reservation_id=None, credits=n_experiments, backend=self.name)

    def settle(self, run_metadata, experiments_completed):
        return None

    def release(self, run_metadata, reason):
        return None


class AstaCreditsBackend:
    """Ai2-hosted Asta credits. Users resolve through Nora like the Asta Gateway does."""

    name = "asta"
    credit_type = "general"

    def __init__(
        self,
        nora_base_url: str,
        credits_base_url: str,
        service_token: str,
        reservation_ttl_seconds: int = 7 * 24 * 3600,
        timeout: float = 10.0,
        session: requests.Session | None = None,
    ):
        self.nora_base_url = nora_base_url.rstrip("/")
        self.credits_base_url = credits_base_url.rstrip("/")
        self.service_token = service_token
        self.reservation_ttl_seconds = reservation_ttl_seconds
        self.timeout = timeout
        self.http = session or requests.Session()

    # -- HTTP helpers -------------------------------------------------------
    def _call(self, method: str, url: str, *, token: str, **kwargs) -> requests.Response:
        try:
            resp = self.http.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as e:
            raise CreditsBackendError(f"{method} {url} failed: {e}") from e
        return resp

    def _credits(self, method: str, path: str, **kwargs) -> requests.Response:
        return self._call(
            method, f"{self.credits_base_url}{path}", token=self.service_token, **kwargs
        )

    # -- identity -----------------------------------------------------------
    def resolve_user(self, auth_token: str | None) -> str:
        """Nora user UUID for the caller; creates the user + signup grant on first sight."""
        if not auth_token:
            raise CreditsBackendError("Asta credits need the caller's bearer token")
        resp = self._call(
            "POST", f"{self.nora_base_url}/api/rest/user/resolve/auth0", token=auth_token
        )
        if resp.status_code != 200:
            raise CreditsBackendError(f"user resolve returned {resp.status_code}")
        body = resp.json()
        user_uuid = body.get("user_uuid") or body.get("id") or (body.get("user") or {}).get("id")
        if not user_uuid:
            raise CreditsBackendError("user resolve response had no user id")
        return str(user_uuid)

    # -- CreditsBackend -----------------------------------------------------
    def balance(self, userid, auth_token, config):
        user_uuid = self.resolve_user(auth_token)
        resp = self._credits("GET", f"/v1/user/{user_uuid}/credits")
        if resp.status_code != 200:
            raise CreditsBackendError(f"credits balance returned {resp.status_code}")
        for summary in resp.json().get("credits", []):
            if summary.get("credit_type") == self.credit_type:
                granted = int(summary.get("granted", summary.get("total", 0)))
                available = int(summary.get("available", 0))
                pending = int(summary.get("reserved", 0))
                consumed = max(0, granted - available - pending)
                return Balance(granted, consumed, pending, available)
        return Balance(0, 0, 0, 0)

    def reserve(self, userid, runid, n_experiments, auth_token, config):
        from utils.credits import InsufficientCreditsError

        amount = asta_credits_for_experiments(n_experiments)
        # Resolve even for free runs so first-time users get their signup grant.
        user_uuid = self.resolve_user(auth_token)
        if amount == 0:
            return Reservation(reservation_id=None, credits=0, backend=self.name)

        request_id = f"autodiscovery-{userid}-{runid}"
        resp = self._credits(
            "POST",
            f"/v1/user/{user_uuid}/credits/{self.credit_type}/reserve",
            json={
                "request_id": request_id,
                "amount": amount,
                "expires_in_seconds": self.reservation_ttl_seconds,
                "metadata": {
                    "source": "autodiscovery",
                    "runid": runid,
                    "n_experiments": n_experiments,
                },
            },
        )
        if resp.status_code == 402:
            available = 0
            with contextlib.suppress(Exception):
                available = int(resp.json().get("available_credits", 0))
            raise InsufficientCreditsError(requested=amount, available=available)
        if resp.status_code not in (200, 201):
            raise CreditsBackendError(f"reserve returned {resp.status_code}")
        return Reservation(
            reservation_id=resp.json().get("request_id", request_id),
            credits=amount,
            backend=self.name,
        )

    def settle(self, run_metadata, experiments_completed):
        reservation_id = run_metadata.get("credits_reservation_id")
        if not reservation_id or run_metadata.get("credits_settled_at"):
            return
        charge = min(
            asta_credits_for_experiments(experiments_completed),
            int(run_metadata.get("credits_reserved") or 0),
        )
        if charge == 0:
            self.release(run_metadata, reason="autodiscovery run charged 0 credits")
            return
        # Nora's consume closes the reservation and returns the unused remainder.
        resp = self._credits(
            "POST", f"/v1/reservation/{reservation_id}/consume", json={"amount": charge}
        )
        if resp.status_code not in (200, 409):  # 409: already closed (retry after success)
            raise CreditsBackendError(f"consume returned {resp.status_code}")

    def release(self, run_metadata, reason):
        reservation_id = run_metadata.get("credits_reservation_id")
        if not reservation_id:
            return
        resp = self._credits(
            "POST", f"/v1/reservation/{reservation_id}/release", json={"reason": reason}
        )
        if resp.status_code not in (200, 409):
            raise CreditsBackendError(f"release returned {resp.status_code}")


_BACKEND_NAMES = ("none", "legacy", "asta")


def _backend_name() -> str:
    name = os.environ.get("CREDITS_BACKEND", "").strip().lower()
    if not name:
        from utils.credits import credits_enabled

        return "legacy" if credits_enabled() else "none"
    if name not in _BACKEND_NAMES:
        raise ValueError(f"CREDITS_BACKEND must be one of {_BACKEND_NAMES}, got {name!r}")
    return name


@lru_cache(maxsize=1)
def _build(name: str) -> CreditsBackend:
    if name == "asta":
        return AstaCreditsBackend(
            nora_base_url=os.environ.get("ASTA_BASE_URL", "https://asta.allen.ai"),
            credits_base_url=os.environ["ASTA_CREDITS_URL"],
            service_token=os.environ["ASTA_CREDITS_TOKEN"],
            reservation_ttl_seconds=int(
                os.environ.get("ASTA_CREDITS_RESERVATION_TTL_SECONDS", 7 * 24 * 3600)
            ),
        )
    if name == "legacy":
        return LegacyCreditsBackend()
    return NoCreditsBackend()


def get_credits_backend() -> CreditsBackend:
    return _build(_backend_name())


def backend_for_run(run_metadata: dict[str, Any]) -> CreditsBackend:
    """The backend that holds a run's credits — the one active when it was submitted.

    Lets in-flight runs finish on the old credits across the cutover flip.
    """
    name = run_metadata.get("credits_backend")
    return _build(name) if name in _BACKEND_NAMES else get_credits_backend()


def settle_run(userid: str, runid: str, config: Any = None) -> bool:
    """Settle a terminal run's credits once and record it in run_details.

    Called when the API observes a run end (cancel) and by the
    ``scripts/settle_credits.py`` sweep, which catches runs that ended without
    the API seeing it (job finished, failed, timed out, or crashed).
    Returns True when this call settled the run.
    """
    from datetime import UTC, datetime

    from autodiscovery_jobs.persistence import count_experiment_results
    from autodiscovery_jobs.run_details import get_run_details, update_run_details

    details = get_run_details(userid, runid)
    if details is None:
        return False
    metadata = details.credits or {}
    if not metadata.get("credits_reservation_id") or metadata.get("credits_settled_at"):
        return False
    try:
        completed = count_experiment_results(userid=userid, jobid=runid, config=config)
        backend_for_run(metadata).settle(metadata, completed)
    except Exception as e:  # noqa: BLE001 - the sweep retries; the hold expires as a backstop
        logger.warning(f"Credit settlement failed for {userid}/{runid}: {e}")
        return False
    update_run_details(
        userid,
        runid,
        {
            "credits": {
                **metadata,
                "credits_settled_at": datetime.now(UTC).isoformat(),
                "credits_experiments_charged": completed,
            }
        },
    )
    return True
