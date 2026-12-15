"""AutoDiscovery's credits derived from job state."""

from autodiscovery_jobs import JobConfig
from autodiscovery_jobs.credits.base import Balance, Reservation
from autodiscovery_jobs.run_details import RunCreditsMetadata

from utils.credits import InsufficientCreditsError, get_cached_user_credits, get_user_credits


class LegacyCreditsBackend:
    """AutoDiscovery's own credits: derived from GCS job state, nothing to settle."""

    name = "legacy"
    experiments_per_credit = 1
    more_credits_url: str | None = None
    live_updates_url: str | None = None

    def balance(
        self,
        userid: str,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Balance:
        c = get_cached_user_credits(userid=userid, config=config)
        return Balance(c.granted, c.consumed, c.pending, c.available)

    def reserve(
        self,
        userid: str,
        runid: str,
        n_experiments: int,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> Reservation:
        c = get_user_credits(userid=userid, config=config)
        if c.available < n_experiments:
            raise InsufficientCreditsError(requested=n_experiments, available=c.available)
        # Pending experiments in GCS are the hold; there is no external reservation.
        return Reservation(reservation_id=None, credits=n_experiments, backend=self.name)

    def settle(self, run_metadata: RunCreditsMetadata, experiments_completed: int) -> None:
        return None

    def release(self, run_metadata: RunCreditsMetadata, reason: str) -> None:
        return None
