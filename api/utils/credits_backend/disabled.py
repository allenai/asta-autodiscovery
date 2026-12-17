"""Credits backend for deployments with credit tracking disabled."""

from autodiscovery_jobs import JobConfig
from autodiscovery_jobs.run_details import RunCreditsMetadata


class NoCreditsBackend:
    name = "none"
    experiments_per_credit = 1
    more_credits_url: str | None = None
    live_updates_url: str | None = None

    def balance(
        self,
        userid: str,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> None:
        return None

    def reserve(
        self,
        userid: str,
        runid: str,
        n_experiments: int,
        auth_token: str | None,
        config: JobConfig | None,
        account_id: str | None = None,
    ) -> None:
        return None

    def settle(self, run_metadata: RunCreditsMetadata, experiments_completed: int) -> None:
        return None

    def release(self, run_metadata: RunCreditsMetadata, reason: str) -> None:
        return None
