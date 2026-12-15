"""Shared interface and value types for credits backends."""

from dataclasses import dataclass
from typing import Protocol

from ..config import JobConfig
from ..run_details import RunCreditsMetadata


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

    def to_metadata(self) -> RunCreditsMetadata:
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


class InsufficientCreditsError(Exception):
    """Raised when user does not have sufficient credits for an operation.

    Attributes:
        requested: Number of credits requested
        available: Number of credits available
        message: Descriptive error message
    """

    def __init__(self, requested: int, available: int, message: str | None = None):
        self.requested = requested
        self.available = available
        self.message = message or (
            f"Insufficient credits: requested {requested}, but only {available} available"
        )
        super().__init__(self.message)


class CreditsBackend(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def experiments_per_credit(self) -> int: ...

    @property
    def more_credits_url(self) -> str | None: ...

    @property
    def live_updates_url(self) -> str | None:
        """WebSocket endpoint pushing balance changes, if supported."""

    # ``auth_token`` is the caller's own bearer token and ``account_id`` their account as
    # an upstream named it; see :func:`parse_caller_credentials`. Either may be ``None``.
    def balance(
        self,
        userid: str,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Balance | None:
        """Balance shown to the user, or ``None`` when credits are not tracked."""

    def reserve(
        self,
        userid: str,
        runid: str,
        n_experiments: int,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Reservation | None:
        """Check and hold credits for a run. Raises ``InsufficientCreditsError``."""

    def settle(self, run_metadata: RunCreditsMetadata, experiments_completed: int) -> None:
        """Charge for completed experiments and return the rest. Idempotent."""

    def release(self, run_metadata: RunCreditsMetadata, reason: str) -> None:
        """Return the whole hold (submission failed before the run started)."""
