"""Settle credits for finished runs whose hold is still open.

Run on a schedule (every 10 minutes) when ``CREDITS_BACKEND=asta``. The API
settles a run as soon as a status check sees it end, so this sweep is for runs
that ended while no one was watching: success, failure, timeout, or a crashed
job. It reads the user-scoped open-hold index and any legacy entries, refreshes
each run's status from the job backend, and settles the ones that have ended.

Settlement is idempotent, so overlapping sweeps are safe. A hold that is never
settled expires in the credits service, uncharged.

It needs the API's environment (store, job backend, and ``ASTA_CREDITS_*``
settings) and runs from the API image::

    python scripts/settle_credits.py
    python scripts/settle_credits.py --reindex   # rebuild the index from every run first
"""

import argparse
import logging
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autodiscovery_jobs import JobConfig  # noqa: E402
from autodiscovery_jobs.persistence import (  # noqa: E402
    list_user_ids,
    list_user_jobs,
    write_credit_hold_index,
)
from autodiscovery_jobs.run_details import get_run_details  # noqa: E402
from utils.credits_backend import get_credits_backend  # noqa: E402
from utils.credits_backend.asta import DEFAULT_RESERVATION_TTL_SECONDS  # noqa: E402
from utils.credits_backend.settlement import needs_settlement, sweep_open_holds  # noqa: E402

logger = logging.getLogger("settle_credits")

# Keep an entry this long past the hold's expiry before giving up on it.
STALE_MARGIN = timedelta(days=1)


def reindex(config: JobConfig) -> int:
    """Index every run with an unsettled hold. Reads every run: for recovery only."""
    indexed = 0
    for userid in list_user_ids(config=config):
        for runid in list_user_jobs(userid=userid, config=config):
            details = get_run_details(userid, runid, config)
            if details is not None and needs_settlement(details.credits):
                write_credit_hold_index(runid, userid, details.created_at, config)
                indexed += 1
    return indexed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="Scan every run for unsettled holds and index them before sweeping.",
    )
    args = parser.parse_args()

    config = JobConfig.from_env()
    if args.reindex:
        logger.info("Indexed %d run(s) with an unsettled hold", reindex(config))

    ttl = getattr(get_credits_backend(), "reservation_ttl_seconds", DEFAULT_RESERVATION_TTL_SECONDS)
    counts = sweep_open_holds(config, stale_after=timedelta(seconds=ttl) + STALE_MARGIN)
    # Each failure is logged above and retried on the next sweep.
    logger.info(
        "Open holds: %(open)d; settled %(settled)d, still running %(running)d, "
        "failed %(failed)d, dropped %(dropped)d",
        counts,
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
