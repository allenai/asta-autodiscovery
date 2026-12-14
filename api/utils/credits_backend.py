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
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Protocol

import requests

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


@dataclass(frozen=True)
class Balance:
    granted: int
    consumed: int
    pending: int
    available: int
    # The user's id in the backend's own system, when it has one (the Asta user UUID).
    account_id: str | None = None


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


class CreditsAccountError(CreditsBackendError):
    """The backend would not identify the caller, so there is no balance to use.

    Unlike other backend errors this does not go away on retry. ``user_message``
    is safe to show the user.
    """

    def __init__(self, detail: str, user_message: str):
        super().__init__(detail)
        self.user_message = user_message


class CreditsBackend(Protocol):
    name: str
    # Pricing and links the UI needs to preview a run's cost and send users for more.
    experiments_per_credit: int
    more_credits_url: str | None
    # graphql-ws endpoint pushing balance changes to the browser, if the backend has one.
    live_updates_url: str | None

    # ``auth_token`` is the caller's own bearer token and ``account_id`` their account as
    # an upstream named it; see :func:`caller_credentials`. Either may be ``None``.
    def balance(
        self, userid: str, auth_token: str | None, config: Any, account_id: str | None = None
    ) -> Balance | None:
        """Balance shown to the user, or ``None`` when credits are not tracked."""

    def reserve(
        self,
        userid: str,
        runid: str,
        n_experiments: int,
        auth_token: str | None,
        config: Any,
        account_id: str | None = None,
    ) -> Reservation | None:
        """Check and hold credits for a run. Raises ``InsufficientCreditsError``."""

    def settle(self, run_metadata: dict[str, Any], experiments_completed: int) -> None:
        """Charge for completed experiments and return the rest. Idempotent."""

    def release(self, run_metadata: dict[str, Any], reason: str) -> None:
        """Return the whole hold (submission failed before the run started)."""


class NoCreditsBackend:
    name = "none"
    experiments_per_credit = 1
    more_credits_url = None
    live_updates_url = None

    def balance(self, userid, auth_token, config, account_id=None):
        return None

    def reserve(self, userid, runid, n_experiments, auth_token, config, account_id=None):
        return None

    def settle(self, run_metadata, experiments_completed):
        return None

    def release(self, run_metadata, reason):
        return None


class LegacyCreditsBackend:
    """AutoDiscovery's own credits: derived from GCS job state, nothing to settle."""

    name = "legacy"
    experiments_per_credit = 1
    more_credits_url = None
    live_updates_url = None

    def balance(self, userid, auth_token, config, account_id=None):
        from utils.credits import get_cached_user_credits

        c = get_cached_user_credits(userid=userid, config=config)
        return Balance(c.granted, c.consumed, c.pending, c.available)

    def reserve(self, userid, runid, n_experiments, auth_token, config, account_id=None):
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
    experiments_per_credit = EXPERIMENTS_PER_ASTA_CREDIT

    def __init__(
        self,
        nora_base_url: str,
        credits_base_url: str,
        service_token: str,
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
        try:
            user_uuid = (resp.json().get("user") or {}).get("uuid")
        except ValueError as e:
            raise CreditsBackendError("user resolve returned invalid JSON") from e
        if not user_uuid:
            raise CreditsBackendError("user resolve response had no user id")
        return str(user_uuid)

    # -- CreditsBackend -----------------------------------------------------
    def balance(self, userid, auth_token, config, account_id=None):
        return self._balance(self.user_uuid(auth_token, account_id))

    def _balance(self, user_uuid: str) -> Balance:
        resp = self._credits("GET", f"/v1/user/{user_uuid}/credits")
        if resp.status_code != 200:
            raise CreditsBackendError(f"credits balance returned {resp.status_code}")
        for summary in resp.json().get("credits", []):
            if summary.get("credit_type") == self.credit_type:
                return Balance(
                    granted=int(summary.get("granted_credits", 0)),
                    consumed=int(summary.get("consumed_credits", 0)),
                    pending=int(summary.get("pending_credits", 0)),
                    available=int(summary.get("available_credits", 0)),
                    account_id=user_uuid,
                )
        return Balance(0, 0, 0, 0, account_id=user_uuid)

    def reserve(self, userid, runid, n_experiments, auth_token, config, account_id=None):
        from utils.credits import InsufficientCreditsError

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
        body = resp.json()
        if not _is_open_hold(body):
            raise CreditsBackendError(
                f"reserve returned a {body.get('status')!r} reservation, not a new hold"
            )
        return Reservation(
            reservation_id=body.get("request_id", request_id),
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

    def release(self, run_metadata, reason):
        reservation_id = run_metadata.get("credits_reservation_id")
        if not reservation_id:
            return
        resp = self._credits(
            "POST", f"/v1/reservation/{reservation_id}/release", json={"reason": reason}
        )
        if resp.status_code != 200:  # also 200 when it was already consumed or released
            raise CreditsBackendError(f"release returned {resp.status_code}")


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
        live_url = os.environ.get("ASTA_CREDITS_LIVE_URL", "").strip()
        return AstaCreditsBackend(
            nora_base_url=os.environ.get("ASTA_BASE_URL", "https://asta.allen.ai"),
            credits_base_url=os.environ["ASTA_CREDITS_URL"],
            service_token=os.environ["ASTA_CREDITS_TOKEN"],
            reservation_ttl_seconds=int(
                os.environ.get(
                    "ASTA_CREDITS_RESERVATION_TTL_SECONDS", DEFAULT_RESERVATION_TTL_SECONDS
                )
            ),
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


def backend_for_run(run_metadata: dict[str, Any]) -> CreditsBackend:
    """The backend that holds a run's credits — the one active when it was submitted.

    Lets in-flight runs finish on the old credits across the cutover flip.
    """
    name = run_metadata.get("credits_backend")
    return _build(name) if name in _BACKEND_NAMES else get_credits_backend()


def caller_credentials(request: Any) -> tuple[str | None, str | None]:
    """``(auth_token, account_id)`` a backend may use to identify an API request's caller.

    A relayed request's bearer is the upstream's shared secret, not the caller's token,
    so it is never passed on; the upstream may name the caller's account instead.
    """
    user = getattr(request, "auth_user", None)
    if user is not None and user.relayed:
        return None, user.account_id
    parts = (request.headers.get("Authorization") or "").split()
    return (parts[-1] if parts else None), None


def needs_settlement(credits_metadata: dict[str, Any] | None) -> bool:
    """Whether a run holds credits in an external reservation not yet settled."""
    metadata = credits_metadata or {}
    return bool(metadata.get("credits_reservation_id")) and not metadata.get("credits_settled_at")


def record_hold(userid: str, runid: str, credits_metadata: dict[str, Any], config: Any = None):
    """Index a just-submitted run's open hold so the settlement sweep can find it.

    Best-effort: without the entry, the hold is still settled when the API sees
    the run end, and otherwise expires in the credits service, uncharged.
    """
    if not needs_settlement(credits_metadata):
        return
    from autodiscovery_jobs.persistence import write_credit_hold_index

    try:
        write_credit_hold_index(runid, userid, datetime.now(UTC).isoformat(), config)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Could not index the credits hold for {userid}/{runid}: {e}")


def settle_run(userid: str, runid: str, config: Any = None) -> bool:
    """Settle a terminal run's credits once and record it in run_details.

    Called when the API sees a run end (a status check or a cancel) and by the
    ``api/scripts/settle_credits.py`` sweep, which catches runs that ended
    while no one was watching. Callers check the run is terminal first.
    Returns True when the run is now settled, by this call or an earlier one.
    """
    from autodiscovery_jobs.persistence import count_experiment_results, delete_credit_hold_index
    from autodiscovery_jobs.run_details import get_run_details, update_run_details

    details = get_run_details(userid, runid, config)
    if details is None:
        return False
    metadata = details.credits or {}
    if not needs_settlement(metadata):
        delete_credit_hold_index(runid, config)
        return True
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
        config,
    )
    delete_credit_hold_index(runid, config)
    return True


def settle_if_finished(userid: str, runid: str, details: Any, config: Any = None) -> None:
    """Settle right away when a status check finds a run has ended. Never raises."""
    if details is None or not details.is_finished or not needs_settlement(details.credits):
        return
    try:
        settle_run(userid, runid, config)
    except Exception as e:  # noqa: BLE001 - the sweep settles it later
        logger.warning(f"Credit settlement on status check failed for {userid}/{runid}: {e}")


def sweep_open_holds(config: Any = None, stale_after: timedelta | None = None) -> dict[str, int]:
    """Settle every indexed hold whose run has ended. Used by the scheduled job.

    Refreshes each run's status from the job backend first, since nothing else
    does for a run no one is watching. An entry still open after ``stale_after``
    is dropped: by then the credits service has expired the hold and returned the
    credits uncharged, so there is nothing left to settle.
    """
    from autodiscovery_jobs.persistence import delete_credit_hold_index, list_credit_hold_index
    from autodiscovery_jobs.run_details import refresh_run_status

    counts = {"open": 0, "settled": 0, "running": 0, "failed": 0, "dropped": 0}
    cutoff = datetime.now(UTC) - stale_after if stale_after is not None else None
    for entry in list_credit_hold_index(config):
        counts["open"] += 1
        userid, runid = entry["userid"], entry["runid"]
        try:
            details = refresh_run_status(userid, runid, config)
            if details is not None and (
                details.is_finished or not needs_settlement(details.credits)
            ):
                if settle_run(userid, runid, config):
                    counts["settled"] += 1
                    continue
                outcome = "failed"
            else:
                # Still running, or its run_details could not be read this time.
                outcome = "running" if details is not None else "failed"
        except Exception as e:  # noqa: BLE001 - one bad entry must not stop the sweep
            logger.warning(f"Could not settle {userid}/{runid}: {e}")
            outcome = "failed"
        if cutoff is not None and _held_before(entry, cutoff):
            logger.warning(f"Dropping {userid}/{runid}: its credits hold has expired unsettled")
            delete_credit_hold_index(runid, config)
            outcome = "dropped"
        counts[outcome] += 1
    return counts


def _held_before(entry: dict[str, Any], cutoff: datetime) -> bool:
    try:
        held_at = datetime.fromisoformat(str(entry.get("held_at")).replace("Z", "+00:00"))
    except ValueError:
        return False
    if held_at.tzinfo is None:
        held_at = held_at.replace(tzinfo=UTC)
    return held_at < cutoff
