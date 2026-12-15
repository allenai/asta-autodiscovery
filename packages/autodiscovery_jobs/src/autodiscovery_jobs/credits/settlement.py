"""Index and settle credit holds for terminal runs."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from ..backends import get_backend
from ..config import JobConfig
from ..persistence import (
    count_experiment_results,
    delete_credit_hold_index,
    list_credit_hold_index,
    write_credit_hold_index,
)
from ..run_details import (
    TERMINAL_STATUSES,
    RunCreditsMetadata,
    RunDetails,
    get_run_details,
    refresh_run_status,
    update_run_details,
)
from .asta import AstaCreditsBackend, asta_backend_from_env
from .base import CreditsBackend, CreditsBackendError

logger = logging.getLogger(__name__)


def backend_for_run(run_metadata: RunCreditsMetadata) -> CreditsBackend:
    """The backend holding a run's external reservation.

    Only Asta makes external reservations, so a hold without a recorded backend
    is Asta's. Settlement uses the backend a run was submitted under, so runs
    in flight across a switch of ``CREDITS_BACKEND`` still settle.
    """
    name = run_metadata.get("credits_backend")
    if name in (None, AstaCreditsBackend.name):
        return asta_backend_from_env()
    raise CreditsBackendError(f"no backend settles {name!r} credit holds")


def needs_settlement(credits_metadata: RunCreditsMetadata | None) -> bool:
    """Whether a run holds credits in an external reservation not yet settled."""
    metadata: RunCreditsMetadata = credits_metadata or {}
    return bool(metadata.get("credits_reservation_id")) and not metadata.get("credits_settled_at")


def record_hold(
    userid: str, runid: str, credits_metadata: RunCreditsMetadata, config: JobConfig | None = None
) -> None:
    """Require an index entry before dispatching a run with an external hold."""
    if not needs_settlement(credits_metadata):
        return
    try:
        write_credit_hold_index(runid, userid, datetime.now(UTC).isoformat(), config)
    except Exception as e:
        raise CreditsBackendError("Could not index the run's credit hold") from e


def settle_run(userid: str, runid: str, config: JobConfig | None = None) -> bool:
    """Settle a terminal run's credits once and record it in run_details.

    Called when the API sees a run end (a status check or a cancel) and by the
    ``scripts/settle_credits.py`` sweep, which catches runs that ended
    while no one was watching. Callers check the run is terminal first.
    Returns True when the run is now settled, by this call or an earlier one.
    """
    details = get_run_details(userid, runid, config)
    if details is None:
        return False
    metadata: RunCreditsMetadata = details.credits or {}
    if not needs_settlement(metadata):
        delete_credit_hold_index(userid, runid, config)
        return True
    try:
        if details.status in {"CANCELLED", "DELETED"} and details.execution_id:
            backend = get_backend(config or JobConfig.from_env())
            status = backend.get_job_status(details.execution_id)
            if status.get("phase", status.get("status")) not in TERMINAL_STATUSES:
                return False
        completed = count_experiment_results(userid=userid, jobid=runid, config=config)
        backend_for_run(metadata).settle(metadata, completed)
    except Exception as e:  # noqa: BLE001 - the sweep retries; the hold expires as a backstop
        logger.warning(f"Credit settlement failed for {userid}/{runid}: {e}")
        return False
    settled_metadata: RunCreditsMetadata = {
        **metadata,
        "credits_settled_at": datetime.now(UTC).isoformat(),
        "credits_experiments_charged": completed,
    }
    update_run_details(userid, runid, {"credits": settled_metadata}, config)
    delete_credit_hold_index(userid, runid, config)
    return True


def settle_if_finished(
    userid: str, runid: str, details: RunDetails | None, config: JobConfig | None = None
) -> None:
    """Settle right away when a status check finds a run has ended. Never raises."""
    if details is None or not details.is_finished or not needs_settlement(details.credits):
        return
    try:
        settle_run(userid, runid, config)
    except Exception as e:  # noqa: BLE001 - the sweep settles it later
        logger.warning(f"Credit settlement on status check failed for {userid}/{runid}: {e}")


def sweep_open_holds(
    config: JobConfig | None = None, stale_after: timedelta | None = None
) -> dict[str, int]:
    """Settle every indexed hold whose run has ended. Used by the scheduled job.

    Refreshes each run's status from the job backend first, since nothing else
    does for a run no one is watching. An entry still open after ``stale_after``
    is dropped: by then the credits service has expired the hold and returned the
    credits uncharged, so there is nothing left to settle.
    """
    counts = {"open": 0, "settled": 0, "running": 0, "failed": 0, "dropped": 0}
    cutoff = datetime.now(UTC) - stale_after if stale_after is not None else None
    for entry in list_credit_hold_index(config):
        counts["open"] += 1
        userid, runid = entry["userid"], entry["runid"]
        try:
            details = refresh_run_status(userid, runid, config)
            if details is not None and (
                (details.is_finished and (details.execution_id or details.credits))
                or (details.execution_id and not needs_settlement(details.credits))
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
            delete_credit_hold_index(userid, runid, config)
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
