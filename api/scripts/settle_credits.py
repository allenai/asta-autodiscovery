"""Settle credits for finished runs whose reservation is still open.

Run on a schedule (e.g. every 10 minutes) when ``CREDITS_BACKEND=asta``. It is the
recovery path for runs that ended without the API observing it: success, failure,
timeout, or a crashed job. Settlement is idempotent, so overlapping sweeps are safe;
a reservation that is never settled still expires in the credits service.

    python -m scripts.settle_credits
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autodiscovery_jobs import JobConfig  # noqa: E402
from autodiscovery_jobs.persistence import list_user_ids, list_user_jobs  # noqa: E402
from autodiscovery_jobs.run_details import TERMINAL_STATUSES, get_run_details  # noqa: E402
from utils.credits_backend import settle_run  # noqa: E402

logger = logging.getLogger("settle_credits")


def sweep(config: JobConfig) -> int:
    settled = 0
    for userid in list_user_ids(config=config):
        for runid in list_user_jobs(userid=userid, config=config):
            details = get_run_details(userid, runid)
            if details is None or details.status not in TERMINAL_STATUSES:
                continue
            credits = details.credits or {}
            if credits.get("credits_reservation_id") and not credits.get("credits_settled_at"):
                settled += settle_run(userid, runid, config)
    return settled


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logger.info("Settled %d run(s)", sweep(JobConfig.from_env()))
