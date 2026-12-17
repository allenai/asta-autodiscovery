"""Backend for the shared Asta credit pool."""

from __future__ import annotations

import contextlib
import logging
import os
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import requests

from ..config import JobConfig
from ..run_details import RunCreditsMetadata
from .base import (
    Balance,
    CreditsAccountError,
    CreditsBackendError,
    InsufficientCreditsError,
    Reservation,
)

logger = logging.getLogger(__name__)

# Asta pricing: 10 experiments per credit, rounded half up per run, so 1–4 are free.
EXPERIMENTS_PER_ASTA_CREDIT = 10
# How long an Asta hold lasts unsettled before the credits service returns it uncharged.
DEFAULT_RESERVATION_TTL_SECONDS = 7 * 24 * 3600


def credits_for_experiments(n_experiments: int, experiments_per_credit: int) -> int:
    """Credits charged for one run of ``n_experiments`` (integer half-up; not ``round()``).

    The UI mirrors this in ``ui/src/app/utils/credits.ts`` to preview a run's cost;
    keep the two in step.
    """
    if n_experiments <= 0:
        return 0
    half = experiments_per_credit // 2
    return (n_experiments + half) // experiments_per_credit


def asta_credits_for_experiments(n_experiments: int) -> int:
    """Asta credits charged for ``n_experiments``."""
    return credits_for_experiments(n_experiments, EXPERIMENTS_PER_ASTA_CREDIT)


class AstaCreditsBackend:
    """Ai2-hosted Asta credits. Users resolve through Nora like the Asta Gateway does."""

    name = "asta"
    credit_type = "general"
    experiments_per_credit = EXPERIMENTS_PER_ASTA_CREDIT

    def __init__(
        self,
        nora_base_url: str,
        credits_base_url: str,
        service_token: str | None,
        reservation_ttl_seconds: int = DEFAULT_RESERVATION_TTL_SECONDS,
        timeout: float = 10.0,
        session: requests.Session | None = None,
        more_credits_url: str | None = None,
        live_updates_url: str | None = None,
        live_updates: bool = True,
    ):
        self.nora_base_url = nora_base_url.rstrip("/")
        self.credits_base_url = credits_base_url.rstrip("/")
        self.more_credits_url = more_credits_url or self.nora_base_url
        # Asta's GraphQL subscriptions endpoint, on the same host as its web app.
        self.live_updates_url = (
            live_updates_url
            or self.nora_base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
            + "/api/graphql/subscriptions"
            if live_updates
            else None
        )
        # Optional while the credits service accepts unauthenticated callers; without
        # it, requests carry no Authorization header and fail once it requires tokens.
        self.service_token = service_token or None
        if self.service_token is None:
            logger.warning("No Asta credits service token; credits requests are unauthenticated")
        self.reservation_ttl_seconds = reservation_ttl_seconds
        self.timeout = timeout
        self.http = session or requests.Session()

    # -- HTTP helpers -------------------------------------------------------
    def _call(
        self, method: str, url: str, *, token: str | None, **kwargs: Any
    ) -> requests.Response:
        try:
            resp = self.http.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"} if token else {},
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as e:
            raise CreditsBackendError(f"{method} {url} failed: {e}") from e
        return resp

    def _credits(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        return self._call(
            method, f"{self.credits_base_url}{path}", token=self.service_token, **kwargs
        )

    # -- identity -----------------------------------------------------------
    def user_uuid(self, auth_token: str | None, account_id: str | None = None) -> str:
        """The caller's Nora user UUID: as an upstream named it, else resolved from their token."""
        if account_id:
            try:
                uuid.UUID(account_id)
            except ValueError:
                raise CreditsAccountError(
                    "the upstream named an account that is not an Asta user id",
                    user_message=self._unidentified_message(),
                ) from None
            return account_id
        if not auth_token:
            # A relayed request whose upstream did not name the caller's Asta user.
            raise CreditsAccountError(
                "no Asta user named and no token of the caller's to resolve",
                user_message=self._unidentified_message(),
            )
        return self.resolve_user(auth_token)

    def _unidentified_message(self) -> str:
        return (
            "We couldn't tell which Asta account this request is for, so it can't use "
            "Asta credits. Try again in a minute; if it keeps happening, check that you "
            f"can sign in to {self.nora_base_url}."
        )

    def resolve_user(self, auth_token: str | None) -> str:
        """Nora user UUID for the caller; creates the user + signup grant on first sight."""
        if not auth_token:
            raise CreditsBackendError("Asta credits need the caller's bearer token")
        resp = self._call(
            "POST", f"{self.nora_base_url}/api/rest/user/resolve/auth0", token=auth_token
        )
        if 400 <= resp.status_code < 500:
            # Nora refused this sign-in (e.g. a token it does not accept); retrying won't help.
            raise CreditsAccountError(
                f"user resolve returned {resp.status_code}",
                user_message=(
                    "We couldn't find your Asta account. Check that you can sign in to "
                    f"{self.nora_base_url} with the account you use here, then try again."
                ),
            )
        if resp.status_code != 200:
            raise CreditsBackendError(f"user resolve returned {resp.status_code}")
        user = _json_object(resp, "user resolve").get("user")
        user_uuid = user.get("uuid") if isinstance(user, dict) else None
        if not isinstance(user_uuid, str) or not user_uuid:
            raise CreditsBackendError("user resolve response had no user id")
        return user_uuid

    # -- CreditsBackend -----------------------------------------------------
    def balance(
        self,
        userid: str,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Balance:
        return self._balance(self.user_uuid(auth_token, account_id))

    def _balance(self, user_uuid: str) -> Balance:
        resp = self._credits("GET", f"/v1/user/{user_uuid}/credits")
        if resp.status_code != 200:
            raise CreditsBackendError(f"credits balance returned {resp.status_code}")
        summaries = _json_object(resp, "credits balance").get("credits", [])
        if not isinstance(summaries, list) or any(not isinstance(s, dict) for s in summaries):
            raise CreditsBackendError("credits balance returned invalid credit summaries")
        for summary in summaries:
            if summary.get("credit_type") == self.credit_type:
                try:
                    return Balance(
                        granted=int(summary.get("granted_credits", 0)),
                        consumed=int(summary.get("consumed_credits", 0)),
                        pending=int(summary.get("pending_credits", 0)),
                        available=int(summary.get("available_credits", 0)),
                        account_id=user_uuid,
                    )
                except (TypeError, ValueError, OverflowError) as e:
                    raise CreditsBackendError("credits balance returned an invalid amount") from e
        return Balance(0, 0, 0, 0, account_id=user_uuid)

    def reserve(
        self,
        userid: str,
        runid: str,
        n_experiments: int,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Reservation:
        amount = asta_credits_for_experiments(n_experiments)
        # Resolve even for free runs so first-time users get their signup grant. (An
        # upstream that names the user resolved them itself, with the same effect.)
        user_uuid = self.user_uuid(auth_token, account_id)
        if amount == 0:
            # Small runs are free, but only for a user who still has credits.
            available = self._balance(user_uuid).available
            if available <= 0:
                raise InsufficientCreditsError(
                    requested=0,
                    available=available,
                    message=f"You have no Asta credits left. Request more at {self.more_credits_url}",
                )
            return Reservation(reservation_id=None, credits=0, backend=self.name)

        # One id per submission. The credits service treats a repeated id as a replay and
        # returns the earlier reservation as it is now (consumed, released, or expired),
        # so a reused id would start a run against a hold that no longer exists.
        request_id = f"autodiscovery-{runid}-{uuid.uuid4().hex}"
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
            raise InsufficientCreditsError(
                requested=amount,
                available=available,
                message=(
                    f"This run needs {amount} Asta credits and you have {available}. "
                    f"Request more at {self.more_credits_url}"
                ),
            )
        if resp.status_code != 200:
            raise CreditsBackendError(f"reserve returned {resp.status_code}")
        body = _json_object(resp, "reserve")
        if not _is_open_hold(body):
            raise CreditsBackendError(
                f"reserve returned a {body.get('status')!r} reservation, not a new hold"
            )
        reservation_id = body.get("request_id", request_id)
        if not isinstance(reservation_id, str) or not reservation_id:
            raise CreditsBackendError("reserve returned an invalid reservation id")
        return Reservation(reservation_id=reservation_id, credits=amount, backend=self.name)

    def settle(self, run_metadata: RunCreditsMetadata, experiments_completed: int) -> None:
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
        # Consume closes the reservation and returns the unused remainder. A repeat of an
        # earlier consume is also a 200.
        resp = self._credits(
            "POST", f"/v1/reservation/{reservation_id}/consume", json={"amount": charge}
        )
        if resp.status_code == 200:
            return
        if _error_code(resp) == "invalid_reservation_state":
            # Released, or expired before we settled: the user is not charged.
            logger.warning(f"Reservation {reservation_id} closed before settlement; not charged")
            return
        raise CreditsBackendError(f"consume returned {resp.status_code}")

    def release(self, run_metadata: RunCreditsMetadata, reason: str) -> None:
        reservation_id = run_metadata.get("credits_reservation_id")
        if not reservation_id:
            return
        resp = self._credits(
            "POST", f"/v1/reservation/{reservation_id}/release", json={"reason": reason}
        )
        if resp.status_code != 200:  # also 200 when it was already consumed or released
            raise CreditsBackendError(f"release returned {resp.status_code}")


def _json_object(resp: requests.Response, operation: str) -> dict[str, Any]:
    try:
        body = resp.json()
    except ValueError as e:
        raise CreditsBackendError(f"{operation} returned invalid JSON") from e
    if not isinstance(body, dict):
        raise CreditsBackendError(f"{operation} returned an unexpected JSON value")
    return body


def _error_code(resp: requests.Response) -> str | None:
    with contextlib.suppress(Exception):
        return resp.json().get("error")
    return None


def _is_open_hold(reservation: dict[str, Any]) -> bool:
    """Whether a reserve response is a live hold rather than a replay of a closed one."""
    if reservation.get("status") != "active":
        return False
    expires_at = reservation.get("expires_at")
    if not expires_at:
        return True
    try:
        expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    return expiry > datetime.now(UTC)


def reservation_ttl_from_env() -> int:
    """``ASTA_CREDITS_RESERVATION_TTL_SECONDS``, or the default. Must be positive."""
    ttl = int(
        os.environ.get("ASTA_CREDITS_RESERVATION_TTL_SECONDS", DEFAULT_RESERVATION_TTL_SECONDS)
    )
    if ttl <= 0:
        raise ValueError("ASTA_CREDITS_RESERVATION_TTL_SECONDS must be positive")
    return ttl


@lru_cache(maxsize=1)
def asta_backend_from_env() -> AstaCreditsBackend:
    """The Asta backend the ``ASTA_*`` settings describe, for the API and the sweep.

    ``ASTA_CREDITS_URL`` is required. ``ASTA_CREDITS_TOKEN`` is optional while the
    credits service accepts unauthenticated callers.
    """
    url = os.environ.get("ASTA_CREDITS_URL", "").strip()
    if not url:
        raise ValueError("The asta credits backend requires ASTA_CREDITS_URL")
    live_url = os.environ.get("ASTA_CREDITS_LIVE_URL", "").strip()
    return AstaCreditsBackend(
        nora_base_url=os.environ.get("ASTA_BASE_URL", "https://asta.allen.ai"),
        credits_base_url=url,
        service_token=os.environ.get("ASTA_CREDITS_TOKEN", "").strip() or None,
        reservation_ttl_seconds=reservation_ttl_from_env(),
        more_credits_url=os.environ.get("ASTA_MORE_CREDITS_URL") or None,
        # A URL overrides the one derived from ASTA_BASE_URL; "none" turns live updates off.
        live_updates_url=live_url if live_url.lower() != "none" else None,
        live_updates=live_url.lower() != "none",
    )
