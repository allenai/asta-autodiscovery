"""Job data persistence — the functional API over the configured object store.

Keys follow the layout in :mod:`autodiscovery_jobs.keys`. Reads and writes go through a swappable :class:`~autodiscovery_jobs.storage.ObjectStore`
(:mod:`autodiscovery_jobs.storage`), so the same layout lives in a GCS bucket or
in a host directory depending on ``STORAGE_BACKEND``. The AD job container sees
the ``users/<userid>/jobs/<jobid>/`` subtree as a filesystem mount either way.
"""

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from . import keys
from .config import JobConfig
from .exceptions import (
    JobAlreadyExistsError,
    JobNotFoundError,
    ObjectNotFoundError,
    StorageError,
)
from .storage import ObjectStore, get_store

logger = logging.getLogger(__name__)

# Root node filename - excluded from experiment counts and lists
# This is the initialization node that doesn't represent a real experiment
ROOT_NODE_FILENAME = "mcts_node_1_0.json"

# Experiment result files written by the MCTS search.
_EXPERIMENT_NODE_PATTERN = re.compile(r"mcts_node_\d+_\d+\.json$")

# Marker object used to materialize data/ and output/ for a new job. Object
# stores have no directories, so an empty placeholder is what makes the prefix
# (and therefore the job) exist. Excluded from every listing that callers see.
PLACEHOLDER_NAME = ".placeholder"


def _store(config: JobConfig | None) -> tuple[ObjectStore, JobConfig]:
    """Return the configured store alongside the config it came from.

    Falls back to the environment rather than bare dataclass defaults: with a
    swappable backend, defaulting silently would send writes to the local
    filesystem in a deployment configured for GCS.
    """
    config = config or JobConfig.from_env()
    return get_store(config), config


def parse_gcs_path(gcs_path: str) -> tuple[str, str]:
    """Parse a GCS URI into bucket and prefix.

    Retained for callers that handle ``gs://`` URIs directly (e.g. Ai2-preloaded
    dataset sources), which stay GCS-specific regardless of the active backend.

    Args:
        gcs_path: Path like "gs://bucket-name/path/to/prefix/"

    Returns:
        Tuple of (bucket_name, key_prefix)

    Example:
        >>> parse_gcs_path("gs://my-bucket/path/to/data/")
        ('my-bucket', 'path/to/data/')
    """
    # Remove gs:// prefix if present
    path = gcs_path.replace("gs://", "")

    # Split into bucket and prefix
    parts = path.split("/", 1)
    bucket_name = parts[0]
    key_prefix = parts[1] if len(parts) > 1 else ""

    # Ensure key_prefix ends with / if it's not empty
    if key_prefix and not key_prefix.endswith("/"):
        key_prefix += "/"

    return bucket_name, key_prefix


def get_user_path(userid: str, config: JobConfig | None = None) -> str:
    """Get the storage URI for a user.

    Args:
        userid: User identifier
        config: Configuration (uses default if None)

    Returns:
        URI like "gs://bucket/users/{userid}/" or "file:///data/users/{userid}/"
    """
    store, _ = _store(config)
    return store.uri(keys.user_prefix(userid))


def get_job_path(userid: str, jobid: str, config: JobConfig | None = None) -> str:
    """Get the storage URI for a specific job.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        URI like "gs://bucket/users/{userid}/jobs/{jobid}/"
    """
    store, _ = _store(config)
    return store.uri(keys.job_prefix(userid, jobid))


def list_user_ids(config: JobConfig | None = None) -> list[str]:
    """List all user IDs with job data.

    Args:
        config: Configuration (uses default if None)

    Returns:
        List of user IDs

    Raises:
        StorageError: If listing fails
    """
    store, _ = _store(config)
    try:
        return store.list_dirs("users/")
    except StorageError:
        raise
    except Exception as e:
        raise StorageError(f"Failed to list users: {e}") from e


def list_user_jobs(userid: str, config: JobConfig | None = None) -> list[str]:
    """List all jobs for a user.

    Args:
        userid: User identifier
        config: Configuration (uses default if None)

    Returns:
        List of job IDs

    Raises:
        StorageError: If listing fails
    """
    store, _ = _store(config)
    try:
        return store.list_dirs(f"{keys.user_prefix(userid)}jobs/")
    except StorageError:
        raise
    except Exception as e:
        raise StorageError(f"Failed to list jobs for user {userid}: {e}") from e


def get_userid_for_job(jobid: str, config: JobConfig | None = None) -> str | None:
    """Find the user ID that owns a given job ID.

    Args:
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        User ID if found, or None if not found

    Raises:
        StorageError: If listing fails
    """
    store, _ = _store(config)

    # The glob is pushed to the service where possible (GCS matchGlob), so this
    # returns at most one object rather than listing the whole bucket. The key is
    # still re-checked because jobid comes from a URL and could contain glob chars.
    try:
        for info in store.list("users/", match_glob=f"users/*/jobs/{jobid}/metadata.json"):
            # key looks like: "users/{userid}/jobs/{jobid}/metadata.json"
            parts = info.key.split("/")
            if len(parts) == 5 and parts[3] == jobid and parts[4] == "metadata.json":
                return parts[1]
        return None  # Not found
    except StorageError:
        raise
    except Exception as e:
        raise StorageError(f"Failed to find user for job {jobid}: {e}") from e


def get_shared_run_index(jobid: str, config: JobConfig | None = None) -> str | None:
    """Look up the owner of a shared run from the index.

    Args:
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        User ID if an index entry exists, None otherwise
    """
    store, _ = _store(config)
    try:
        data = json.loads(store.read_text(keys.shared_run_index_key(jobid)))
        return data["userid"]
    except Exception:
        return None


def write_shared_run_index(jobid: str, userid: str, config: JobConfig | None = None) -> None:
    """Write an index entry mapping a shared run to its owner.

    Args:
        jobid: Job identifier
        userid: User ID of the run owner
        config: Configuration (uses default if None)
    """
    store, _ = _store(config)
    try:  # noqa: SIM105
        store.write_text(
            keys.shared_run_index_key(jobid), json.dumps({"runid": jobid, "userid": userid})
        )
    except Exception:
        pass  # Best-effort; the glob fallback covers misses


def delete_shared_run_index(jobid: str, config: JobConfig | None = None) -> None:
    """Remove a shared run index entry.

    Args:
        jobid: Job identifier
        config: Configuration (uses default if None)
    """
    store, _ = _store(config)
    try:  # noqa: SIM105
        store.delete(keys.shared_run_index_key(jobid))
    except Exception:
        pass  # Best-effort; entry may not exist


def write_credit_hold_index(
    jobid: str, userid: str, held_at: str, config: JobConfig | None = None
) -> None:
    """Mark a run as holding credits that still need settling.

    The run's own ``run_details.json`` carries the hold; this entry only lets the
    settlement sweep find open holds without reading every run.

    Args:
        jobid: Job identifier
        userid: User ID of the run owner
        held_at: ISO timestamp when the credits were held
        config: Configuration (uses default if None)

    Raises:
        Exception: If the entry could not be written.
    """
    store, _ = _store(config)
    store.write_text(
        keys.credit_hold_index_key(userid, jobid),
        json.dumps({"runid": jobid, "userid": userid, "held_at": held_at}),
        content_type="application/json",
    )


_LEGACY_CREDIT_HOLD_INDEX_PREFIX = "index/credit-holds/"


def delete_credit_hold_index(userid: str, jobid: str, config: JobConfig | None = None) -> None:
    """Remove this user's open-hold entry after settlement."""
    store, _ = _store(config)
    try:  # noqa: SIM105
        store.delete(keys.credit_hold_index_key(userid, jobid))
    except Exception:
        pass
    legacy_key = f"{_LEGACY_CREDIT_HOLD_INDEX_PREFIX}{jobid}"
    try:
        if json.loads(store.read_text(legacy_key))["userid"] == userid:
            store.delete(legacy_key)
    except Exception:
        pass


def list_credit_hold_index(config: JobConfig | None = None) -> list[dict[str, str]]:
    """Open holds, oldest first. Prefer user-scoped entries over older duplicates."""
    store, _ = _store(config)
    entries: dict[tuple[str, str], dict[str, str]] = {}
    for prefix in (_LEGACY_CREDIT_HOLD_INDEX_PREFIX, keys.CREDIT_HOLD_INDEX_PREFIX):
        for info in store.list(prefix):
            try:
                entry = json.loads(store.read_text(info.key))
            except Exception:
                continue
            if not isinstance(entry, dict):
                continue
            userid, runid = entry.get("userid"), entry.get("runid")
            if isinstance(userid, str) and userid and isinstance(runid, str) and runid:
                entries[userid, runid] = entry
    return sorted(entries.values(), key=lambda e: e.get("held_at") or "")


def job_exists(userid: str, jobid: str, config: JobConfig | None = None) -> bool:
    """Check if a job directory exists.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        True if job exists, False otherwise
    """
    store, _ = _store(config)
    try:
        return any(store.list(keys.job_prefix(userid, jobid), limit=1))
    except Exception:
        return False


def create_job_directory(
    userid: str, jobid: str, config: JobConfig | None = None, overwrite: bool = False
) -> str:
    """Create a new job directory structure.

    Creates:
        users/{userid}/jobs/{jobid}/data/
        users/{userid}/jobs/{jobid}/output/

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)
        overwrite: If True, don't raise error if job exists

    Returns:
        Storage URI of the created job directory

    Raises:
        JobAlreadyExistsError: If job exists and overwrite=False
        StorageError: If creation fails
    """
    store, config = _store(config)

    if not overwrite and job_exists(userid, jobid, config):
        raise JobAlreadyExistsError(f"Job {jobid} already exists for user {userid}")

    base = keys.job_prefix(userid, jobid)

    try:
        # Create placeholder files to establish directory structure
        for subdir in ["data", "output"]:
            store.write_bytes(f"{base}{subdir}/{PLACEHOLDER_NAME}", b"")

        return store.uri(base)
    except Exception as e:
        raise StorageError(f"Failed to create job directory: {e}") from e


def copy_job_data_files(
    source_userid: str,
    source_jobid: str,
    dest_userid: str,
    dest_jobid: str,
    config: JobConfig | None = None,
) -> list[str]:
    """Copy dataset files from one job's data/ directory to another.

    Copies within the store, so on GCS the data never flows through the API
    server.

    Args:
        source_userid: User who owns the source job
        source_jobid: Source job identifier
        dest_userid: User who owns the destination job
        dest_jobid: Destination job identifier
        config: Configuration (uses default if None)

    Returns:
        List of copied filenames

    Raises:
        StorageError: If copy fails
    """
    store, _ = _store(config)

    source_prefix = f"{keys.job_prefix(source_userid, source_jobid)}data/"
    dest_prefix = f"{keys.job_prefix(dest_userid, dest_jobid)}data/"

    copied_files: list[str] = []

    try:
        for info in store.list(source_prefix):
            filename = info.key[len(source_prefix) :]
            if not filename or filename == PLACEHOLDER_NAME:
                continue
            store.copy(info.key, f"{dest_prefix}{filename}")
            copied_files.append(filename)

        return copied_files
    except Exception as e:
        raise StorageError(f"Failed to copy job data files: {e}") from e


def has_data_files(
    userid: str,
    jobid: str,
    config: JobConfig | None = None,
) -> bool:
    """Check if a job has any non-placeholder data files.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        True if the job's data/ directory contains at least one real file
    """
    store, _ = _store(config)
    prefix = f"{keys.job_prefix(userid, jobid)}data/"

    for info in store.list(prefix, limit=10):
        filename = info.key[len(prefix) :]
        if filename and filename != PLACEHOLDER_NAME:
            return True
    return False


def delete_job_directory(userid: str, jobid: str, config: JobConfig | None = None) -> None:
    """Delete a job directory and all its contents.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If deletion fails
    """
    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    prefix = keys.job_prefix(userid, jobid)

    try:
        # Materialize the listing before deleting, so mutation can't disturb it.
        for key in [info.key for info in store.list(prefix)]:
            store.delete(key)
    except Exception as e:
        raise StorageError(f"Failed to delete job directory: {e}") from e


def soft_delete_job(userid: str, jobid: str, config: JobConfig | None = None) -> dict[str, Any]:
    """Soft delete a job by removing user data but preserving results and metadata.

    This function:
    1. Deletes all files in data/ directory except .placeholder files
    2. Updates run_details.json to mark status as DELETED with timestamp
    3. Preserves metadata.json, run_details.json, and all output/ files

    This operation is idempotent - can be called multiple times safely.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        Dictionary with keys:
        - deleted_files: List of storage URIs that were deleted
        - preserved_files: Count of preserved files
        - status: "DELETED"
        - deleted_at: ISO timestamp

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If deletion or status update fails
    """
    from datetime import UTC, datetime

    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    job_prefix = keys.job_prefix(userid, jobid)
    data_prefix = f"{job_prefix}data/"
    deleted_files = []

    try:
        for key in [info.key for info in store.list(data_prefix)]:
            # Skip placeholder files
            if key.endswith(PLACEHOLDER_NAME):
                continue

            deleted_files.append(store.uri(key))
            store.delete(key)

        # Count preserved files (metadata.json, run_details.json, output/*)
        preserved_count = sum(1 for _ in store.list(job_prefix))

        # Update run_details.json to mark as DELETED
        from .run_details import update_run_details

        deleted_at = datetime.now(UTC).isoformat()
        update_run_details(
            userid,
            jobid,
            {
                "status": "DELETED",
                "status_checked_at": deleted_at,
            },
            config,
        )

        return {
            "deleted_files": deleted_files,
            "preserved_files": preserved_count,
            "status": "DELETED",
            "deleted_at": deleted_at,
        }

    except Exception as e:
        raise StorageError(f"Failed to soft delete job: {e}") from e


def upload_dataset(
    userid: str,
    jobid: str,
    local_path: Path,
    config: JobConfig | None = None,
    remote_name: str | None = None,
) -> str:
    """Upload dataset file(s) to job's data directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        local_path: Local file or directory path
        config: Configuration (uses default if None)
        remote_name: Optional remote filename (only for single files)

    Returns:
        Storage URI of the data directory

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If upload fails
    """
    store, config = _store(config)
    local_path = Path(local_path)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    data_prefix = f"{keys.job_prefix(userid, jobid)}data/"

    try:
        if local_path.is_file():
            # Upload single file
            filename = remote_name or local_path.name
            store.upload_file(f"{data_prefix}{filename}", local_path)
        elif local_path.is_dir():
            # Upload directory contents
            for file_path in local_path.rglob("*"):
                if file_path.is_file():
                    relative_path = file_path.relative_to(local_path)
                    store.upload_file(f"{data_prefix}{relative_path.as_posix()}", file_path)
        else:
            raise StorageError(f"Path not found: {local_path}")

        return store.uri(data_prefix)
    except Exception as e:
        raise StorageError(f"Failed to upload dataset: {e}") from e


def expire_datasets(
    userid: str,
    jobid: str,
    max_age_days: int,
    dry_run: bool,
    config: JobConfig | None = None,
) -> list[str]:
    """Delete uploaded dataset files from job's data directory.

    This removes all files in the data/ directory to comply with data retention
    policies. Job metadata, results, and other files are preserved.

    Args:
        userid: User identifier
        jobid: Job identifier
        max_age_days: Only delete files older than this many days
        dry_run: If True, don't delete files, just return what would be deleted
        config: Configuration (uses default if None)

    Returns:
        List of storage URIs that were deleted (or would be deleted if dry_run=True)

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If deletion fails
    """
    from datetime import UTC, datetime, timedelta

    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    prefix = f"{keys.job_prefix(userid, jobid)}data/"

    # Calculate cutoff time
    cutoff_time = datetime.now(UTC) - timedelta(days=max_age_days)

    try:
        expired_paths = []

        for info in list(store.list(prefix)):
            # Skip placeholder files
            if info.key.endswith(PLACEHOLDER_NAME):
                continue

            # Check age
            if not info.created_at or info.created_at >= cutoff_time:
                continue

            # Record the path
            expired_paths.append(store.uri(info.key))

            # Delete if not dry run
            if not dry_run:
                logger.info("Deleting dataset file: %s", store.uri(info.key))
                store.delete(info.key)

        return expired_paths
    except Exception as e:
        raise StorageError(f"Failed to expire datasets: {e}") from e


def upload_metadata(
    userid: str, jobid: str, metadata: dict[str, Any], config: JobConfig | None = None
) -> str:
    """Upload metadata.json to job directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        metadata: Metadata dictionary
        config: Configuration (uses default if None)

    Returns:
        Storage URI of the uploaded metadata

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If upload fails
    """
    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    key = f"{keys.job_prefix(userid, jobid)}metadata.json"

    try:
        store.write_text(key, json.dumps(metadata, indent=2), content_type="application/json")
        return store.uri(key)
    except Exception as e:
        raise StorageError(f"Failed to upload metadata: {e}") from e


def upload_job_args(
    userid: str, jobid: str, args: dict[str, Any], config: JobConfig | None = None
) -> str:
    """Upload args.json to job's output directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        args: Arguments dictionary
        config: Configuration (uses default if None)

    Returns:
        Storage URI of the saved args file

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If upload fails
    """
    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    key = f"{keys.job_prefix(userid, jobid)}output/args.json"

    try:
        store.write_text(key, json.dumps(args, indent=2), content_type="application/json")
        return store.uri(key)
    except Exception as e:
        raise StorageError(f"Failed to save job args: {e}") from e


def get_metadata_or_none(
    userid: str, jobid: str, config: JobConfig | None = None
) -> dict[str, Any] | None:
    """Read metadata.json, returning ``None`` when it is absent.

    This is the single-round-trip form for callers, such as credit
    aggregation, where a job prefix without metadata is expected to be
    skipped rather than distinguished from an entirely absent job.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        Metadata dictionary, or None if metadata.json does not exist

    Raises:
        StorageError: If the read fails for any reason other than absence
    """
    store, _ = _store(config)

    try:
        return json.loads(store.read_text(f"{keys.job_prefix(userid, jobid)}metadata.json"))
    except ObjectNotFoundError:
        return None
    except Exception as e:
        raise StorageError(f"Failed to download metadata: {e}") from e


def get_metadata(userid: str, jobid: str, config: JobConfig | None = None) -> dict[str, Any]:
    """Download and parse metadata.json from job directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        Metadata dictionary

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If download fails
    """
    config = config or JobConfig.from_env()

    # Read directly instead of pre-checking existence with a separate list
    # request. On a miss we fall back to job_exists() only to preserve the
    # historical exception contract (JobNotFoundError vs StorageError); the common
    # case where metadata.json exists costs a single round-trip.
    metadata = get_metadata_or_none(userid, jobid, config)
    if metadata is not None:
        return metadata
    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")
    raise StorageError(f"Failed to download metadata: metadata.json not found for job {jobid}")


def get_job_results(userid: str, jobid: str, config: JobConfig | None = None) -> list[str]:
    """List all result files from a job's output directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        List of storage URIs of result files

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If listing fails
    """
    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    prefix = f"{keys.job_prefix(userid, jobid)}output/"

    try:
        return [
            store.uri(info.key)
            for info in store.list(prefix)
            if not info.key.endswith(PLACEHOLDER_NAME)
        ]
    except Exception as e:
        raise StorageError(f"Failed to list job results: {e}") from e


def download_job_results(
    userid: str, jobid: str, local_dir: Path, config: JobConfig | None = None
) -> list[Path]:
    """Download all job results to a local directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        local_dir: Local directory to download to
        config: Configuration (uses default if None)

    Returns:
        List of local file paths that were downloaded

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If download fails
    """
    store, config = _store(config)
    local_dir = Path(local_dir)
    local_dir.mkdir(parents=True, exist_ok=True)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    prefix = f"{keys.job_prefix(userid, jobid)}output/"

    try:
        downloaded = []

        for info in store.list(prefix):
            # Skip placeholder files
            if info.key.endswith(PLACEHOLDER_NAME):
                continue

            # Get relative path from output/ directory
            local_path = local_dir / info.key[len(prefix) :]

            # Create parent directories
            local_path.parent.mkdir(parents=True, exist_ok=True)

            store.download_file(info.key, local_path)
            downloaded.append(local_path)

        return downloaded
    except Exception as e:
        raise StorageError(f"Failed to download job results: {e}") from e


def count_experiment_results(userid: str, jobid: str, config: JobConfig | None = None) -> int:
    """Count completed experiment result files in a job's output directory.

    Counts files matching the pattern: mcts_node_{level}_{index}.json

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        Number of experiment result files found (0 if error or none found)

    Example:
        >>> count_experiment_results("user123", "job456")
        5
    """
    store, _ = _store(config)

    prefix = f"{keys.job_prefix(userid, jobid)}output/"

    try:
        count = 0
        for info in store.list(prefix, limit=10000):
            filename = info.key.split("/")[-1]
            if _EXPERIMENT_NODE_PATTERN.match(filename) and filename != ROOT_NODE_FILENAME:
                count += 1
        return count
    except Exception as e:
        # Log error but return 0 to allow graceful degradation
        logging.error(f"Failed to count experiment results for job {jobid}: {e}")
        return 0


def get_job_args(userid: str, jobid: str, config: JobConfig | None = None) -> dict | None:
    """Read and parse args.json from a job's output directory.

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        Dictionary containing job arguments, or None if file doesn't exist or parsing fails

    Example:
        >>> args = get_job_args("user123", "job456")
        >>> args.get("n_experiments", 0)
        10
    """
    store, _ = _store(config)

    key = f"{keys.job_prefix(userid, jobid)}output/args.json"

    # Read directly rather than pre-checking existence with a separate
    # request; a miss surfaces as ObjectNotFoundError and is handled like before.
    try:
        return json.loads(store.read_text(key))
    except ObjectNotFoundError:
        logging.warning(f"args.json not found for job {jobid}")
        return None
    except json.JSONDecodeError as e:
        logging.warning(f"Invalid JSON in args.json for job {jobid}: {e}")
        return None
    except Exception as e:
        logging.error(f"Failed to read args.json for job {jobid}: {e}")
        return None


def list_experiment_files(userid: str, jobid: str, config: JobConfig | None = None) -> list[str]:
    """List all experiment node files in a job's output directory.

    Lists files matching the pattern: mcts_node_{level}_{index}.json

    Args:
        userid: User identifier
        jobid: Job identifier
        config: Configuration (uses default if None)

    Returns:
        List of filenames (not full paths)

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If listing fails
    """
    store, config = _store(config)

    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    prefix = f"{keys.job_prefix(userid, jobid)}output/"

    try:
        filenames = []
        for info in store.list(prefix):
            filename = info.key.split("/")[-1]
            if _EXPERIMENT_NODE_PATTERN.match(filename) and filename != ROOT_NODE_FILENAME:
                filenames.append(filename)
        return sorted(filenames)
    except Exception as e:
        raise StorageError(f"Failed to list experiment files for job {jobid}: {e}") from e


def read_experiment_node(
    userid: str, jobid: str, filename: str, config: JobConfig | None = None
) -> dict | None:
    """Read and parse a single experiment node JSON file.

    Args:
        userid: User identifier
        jobid: Job identifier
        filename: Experiment node filename (e.g., "mcts_node_0_0.json")
        config: Configuration (uses default if None)

    Returns:
        Dictionary containing parsed node data, or None if file doesn't exist or parsing fails

    Example:
        >>> node = read_experiment_node("user123", "job456", "mcts_node_0_0.json")
        >>> node.get("id")
        "node_0_0"
    """
    store, _ = _store(config)

    key = f"{keys.job_prefix(userid, jobid)}output/{filename}"

    try:
        return json.loads(store.read_text(key))
    except ObjectNotFoundError:
        logging.warning(f"Experiment node file not found: {filename} for job {jobid}")
        return None
    except json.JSONDecodeError as e:
        logging.warning(f"Invalid JSON in {filename} for job {jobid}: {e}")
        return None
    except Exception as e:
        logging.error(f"Failed to read experiment node {filename} for job {jobid}: {e}")
        return None


def read_rich_outputs(
    userid: str,
    jobid: str,
    level: int,
    index: int,
    config: JobConfig | None = None,
) -> list[dict[str, Any]]:
    """Read rich output bundles for a specific experiment node.

    Args:
        userid: User identifier
        jobid: Job identifier
        level: Node level in the MCTS tree
        index: Node index in the MCTS tree
        config: Configuration (uses default if None)

    Returns:
        List of rich output bundles (each bundle is a MIME-type keyed dict).
        Returns an empty list when no rich outputs are found or parsing fails.
    """
    store, _ = _store(config)

    filename = f"ro_{level}_{index}.json"
    key = f"{keys.job_prefix(userid, jobid)}output/rich_outputs/{filename}"

    try:
        parsed = json.loads(store.read_text(key))
        if not isinstance(parsed, list):
            logging.warning(
                "Invalid rich output payload in %s for job %s: expected list",
                filename,
                jobid,
            )
            return []
        return parsed
    except ObjectNotFoundError:
        logging.warning("Rich output file not found: %s for job %s", filename, jobid)
        return []
    except json.JSONDecodeError as e:
        logging.warning(f"Invalid JSON in {filename} for job {jobid}: {e}")
        return []
    except Exception as e:
        logging.error(f"Failed to read rich outputs {filename} for job {jobid}: {e}")
        return []


def dataset_key(userid: str, jobid: str, filename: str) -> str:
    """Return the object key an uploaded dataset file lands at.

    Exposed so the API can accept a browser upload itself (for backends without
    presigned URLs) and write it to exactly the same key.

    Args:
        userid: User identifier
        jobid: Job identifier
        filename: Uploaded file's name

    Returns:
        Object key under the job's data/ prefix.
    """
    return f"{keys.job_prefix(userid, jobid)}data/{filename}"


#: Name of the file at the top of a data-library directory that describes it —
#: the data library's equivalent of the description paired with an upload.
DATALIB_README_NAME = "README.md"


#: Scopes a data-library directory can belong to.
DATALIB_SCOPE_GLOBAL = "global"
DATALIB_SCOPE_USER = "user"


#: How many files of a data-library directory are listed to tally its file
#: types. Listing runs whenever the picker loads, so it is capped; a directory
#: with more files reports ``file_count_capped``.
DATALIB_FILE_COUNT_LIMIT = 2000


@dataclass(frozen=True)
class DatalibDir:
    """One selectable top-level data-library directory.

    ``file_types`` maps lowercase extensions without the dot (``""`` for none)
    to file counts, most common first. It and ``file_count`` cover at most
    :data:`DATALIB_FILE_COUNT_LIMIT` files; ``file_count_capped`` says when the
    directory holds more. The top-level ``README.md`` is not counted.
    """

    name: str
    description: str | None
    scope: str = DATALIB_SCOPE_USER
    file_types: dict[str, int] = field(default_factory=dict)
    file_count: int = 0
    file_count_capped: bool = False


def _tally_file_types(
    store: ObjectStore, prefix: str, limit: int
) -> tuple[dict[str, int], int, bool]:
    """Count a prefix's files by extension, up to ``limit`` of them.

    Lists two extra objects: one to detect that there are more, one for the
    README, which is skipped.
    """
    counts: Counter[str] = Counter()
    seen = 0
    for info in store.list(prefix, limit=limit + 2):
        rel = info.key[len(prefix) :]
        if rel == DATALIB_README_NAME:
            continue
        if seen == limit:
            return dict(counts.most_common()), seen, True
        seen += 1
        counts[PurePosixPath(rel).suffix.lower().lstrip(".")] += 1
    return dict(counts.most_common()), seen, False


def _library_label(userid: str | None) -> str:
    return "the global data library" if userid is None else f"data library for user {userid}"


def list_datalib_dirs(
    userid: str | None,
    config: JobConfig | None = None,
    *,
    max_description_chars: int = 4000,
) -> list[DatalibDir]:
    """List a data library's top-level directories, with their READMEs.

    Args:
        userid: User identifier, or ``None`` for the global library
        config: Configuration (uses default if None)
        max_description_chars: Truncate each README to this many characters.

    Returns:
        The directories sorted by name; ``description`` is ``None`` when a
        directory has no README.

    Raises:
        StorageError: If listing fails
    """
    store, _ = _store(config)
    prefix = keys.datalib_prefix(userid)
    try:
        names = sorted(store.list_dirs(prefix))
    except StorageError:
        raise
    except Exception as e:
        raise StorageError(f"Failed to list {_library_label(userid)}: {e}") from e

    scope = DATALIB_SCOPE_GLOBAL if userid is None else DATALIB_SCOPE_USER
    dirs = []
    for name in names:
        try:
            keys.validate_datalib_dirname(name)
        except ValueError:
            # Not selectable (e.g. a dot-directory), so not listed either.
            continue
        readme_key = f"{keys.datalib_dir(userid, name)}/{DATALIB_README_NAME}"
        try:
            description = store.read_text(readme_key)[:max_description_chars]
        except ObjectNotFoundError:
            description = None
        except Exception as e:
            logger.warning("Failed to read %s: %s", readme_key, e)
            description = None
        try:
            file_types, file_count, capped = _tally_file_types(
                store, f"{keys.datalib_dir(userid, name)}/", DATALIB_FILE_COUNT_LIMIT
            )
        except Exception as e:
            logger.warning("Failed to tally files in data library directory %s: %s", name, e)
            file_types, file_count, capped = {}, 0, False
        dirs.append(
            DatalibDir(
                name=name,
                description=description,
                scope=scope,
                file_types=file_types,
                file_count=file_count,
                file_count_capped=capped,
            )
        )
    return dirs


def missing_datalib_dirs(
    userid: str | None, dirnames: list[str], config: JobConfig | None = None
) -> list[str]:
    """Return which of ``dirnames`` are not in a data library.

    ``userid=None`` checks the global library.

    Raises:
        ValueError: If any name is not a valid top-level directory name.
        StorageError: If listing fails
    """
    for name in dirnames:
        keys.validate_datalib_dirname(name)
    store, _ = _store(config)
    try:
        present = set(store.list_dirs(keys.datalib_prefix(userid)))
    except StorageError:
        raise
    except Exception as e:
        raise StorageError(f"Failed to list {_library_label(userid)}: {e}") from e
    return [name for name in dirnames if name not in present]


def generate_upload_url(
    userid: str,
    jobid: str,
    filename: str,
    content_type: str = "application/octet-stream",
    expiration_seconds: int = 3600,  # 1 hour default
    config: JobConfig | None = None,
) -> dict[str, Any]:
    """Generate a URL the browser can upload a dataset file directly to.

    Backends that support capability URLs (GCS presigned URLs) return one, so the
    bytes never touch the application server. Backends without that notion (the
    filesystem store) return ``upload_url=None``, and the caller is responsible
    for receiving the upload itself and writing it to ``storage_path``.

    Args:
        userid: User identifier
        jobid: Job identifier
        filename: Name of file to upload
        content_type: MIME type of the file
        expiration_seconds: Number of seconds until URL expires (default: 3600 = 1 hour)
        config: Configuration (uses default if None)

    Returns:
        Dictionary with:
        - upload_url: Direct-upload URL, or None if the backend has none
        - storage_path: URI the file will be stored at
        - key: Object key the file will be stored at

    Raises:
        JobNotFoundError: If job doesn't exist
        StorageError: If URL generation fails

    Example:
        >>> result = generate_upload_url("user123", "job456", "data.csv", "text/csv")
        >>> result['upload_url']
        'https://storage.googleapis.com/...'
        >>> result['storage_path']
        'gs://example-bucket/users/user123/jobs/job456/data/data.csv'
    """
    store, config = _store(config)

    # Verify job exists
    if not job_exists(userid, jobid, config):
        raise JobNotFoundError(f"Job {jobid} not found for user {userid}")

    key = dataset_key(userid, jobid, filename)

    try:
        upload_url = store.signed_upload_url(key, content_type, expiration_seconds)
    except Exception as e:
        raise StorageError(f"Failed to generate upload URL: {e}") from e

    return {
        "upload_url": upload_url,
        "storage_path": store.uri(key),
        "key": key,
    }


# ---------------------------------------------------------------------------
# Per-user erasure (maintainer-only)
#
# Everything below implements a permanent, per-subject purge used to satisfy a
# "right to be forgotten" request. It is deliberately NOT surfaced on JobManager
# or any HTTP route: the only intended caller is scripts/purge_user_data.py,
# run by a system maintainer. See scripts/README.md.
# ---------------------------------------------------------------------------


@dataclass
class UserDataSummary:
    """Inventory of everything stored for one user in the configured store.

    Attributes:
        userid: The subject the inventory was taken for.
        location: Root URI of the store the objects live in (``gs://bucket`` or
            ``file:///path``), for display in maintainer output.
        object_count: Number of objects under ``users/{userid}/``.
        total_bytes: Combined size of those objects.
        job_ids: Job identifiers found under the user prefix.
        active_job_ids: Jobs whose run_details.json shows a non-terminal status.
            These can still write to the store, so they must be cancelled before
            a purge to make the erasure final.
        shared_run_ids: Jobs with an ``index/shared-runs/`` entry naming the user.
            The entry itself stores the userid, so it is in scope for erasure.
        has_user_profile: Whether ``users/{userid}/user.json`` (credits) exists.
        object_paths: Every object key under the user prefix, sorted.
    """

    userid: str
    location: str
    object_count: int
    total_bytes: int
    job_ids: list[str]
    active_job_ids: list[str]
    shared_run_ids: list[str]
    has_user_profile: bool
    object_paths: list[str]

    @property
    def is_empty(self) -> bool:
        """Whether the subject has no data left anywhere this summary covers."""
        return self.object_count == 0 and not self.shared_run_ids


def _validate_userid(userid: str) -> str:
    """Reject user IDs that would widen a purge beyond a single subject.

    Args:
        userid: Candidate user identifier (an Auth0 ``sub``).

    Returns:
        The validated user identifier.

    Raises:
        ValueError: If the identifier is empty or contains a path separator.
    """
    if not userid or not userid.strip():
        raise ValueError("userid must be a non-empty string")
    if "/" in userid:
        raise ValueError(f"userid must not contain '/': {userid!r}")
    return userid


def _shared_run_ids_for_user(store: ObjectStore, userid: str) -> list[str]:
    """List shared-run index entries owned by a user.

    Scans the whole index rather than deriving entries from the user's job
    directories: an entry can outlive its job directory, and the entry body
    stores the userid, so a stale one would leave the subject named in the
    store after a purge.

    Args:
        store: Store holding the index.
        userid: User identifier to match.

    Returns:
        Sorted job IDs whose index entry names this user.
    """
    matches: list[str] = []
    for info in store.list("index/shared-runs/"):
        jobid = info.key.rsplit("/", 1)[-1]
        if not jobid:
            continue
        try:
            entry = json.loads(store.read_text(info.key))
        except Exception:
            continue
        if isinstance(entry, dict) and entry.get("userid") == userid:
            matches.append(jobid)
    return sorted(matches)


def summarize_user_data(userid: str, config: JobConfig | None = None) -> UserDataSummary:
    """Inventory every object stored for a user, without deleting anything.

    Intended as the review step a maintainer reads before authorizing an
    irreversible purge (see :func:`purge_user_data`).

    Args:
        userid: User identifier (Auth0 ``sub``).
        config: Configuration (uses default if None).

    Returns:
        A :class:`UserDataSummary` describing the subject's footprint.

    Raises:
        ValueError: If ``userid`` is empty or contains a path separator.
        StorageError: If the store cannot be listed.
    """
    from .run_details import TERMINAL_STATUSES, get_run_details

    _validate_userid(userid)
    store, config = _store(config)

    user_prefix = keys.user_prefix(userid)
    jobs_prefix = f"{user_prefix}jobs/"
    profile_key = f"{user_prefix}user.json"

    try:
        object_paths: list[str] = []
        total_bytes = 0
        job_ids: set[str] = set()
        has_user_profile = False

        for info in store.list(user_prefix):
            object_paths.append(info.key)
            total_bytes += info.size or 0
            if info.key == profile_key:
                has_user_profile = True
            if info.key.startswith(jobs_prefix):
                remainder = info.key[len(jobs_prefix) :]
                jobid = remainder.split("/", 1)[0]
                if jobid:
                    job_ids.add(jobid)

        shared_run_ids = _shared_run_ids_for_user(store, userid)
    except Exception as e:
        raise StorageError(f"Failed to summarize data for user {userid}: {e}") from e

    active_job_ids = []
    for jobid in sorted(job_ids):
        details = get_run_details(userid, jobid, config)
        if details is not None and details.status not in TERMINAL_STATUSES:
            active_job_ids.append(jobid)

    return UserDataSummary(
        userid=userid,
        location=store.root_uri,
        object_count=len(object_paths),
        total_bytes=total_bytes,
        job_ids=sorted(job_ids),
        active_job_ids=active_job_ids,
        shared_run_ids=shared_run_ids,
        has_user_profile=has_user_profile,
        object_paths=sorted(object_paths),
    )


def purge_user_data(
    userid: str,
    config: JobConfig | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Permanently erase every object stored for a user in the configured store.

    Unlike :func:`soft_delete_job`, this preserves nothing: uploaded datasets,
    results, metadata, run details and the credits profile under
    ``users/{userid}/`` are deleted outright, along with the user's shared-run
    index entries. **There is no recovery path.** Only
    :func:`summarize_user_data` should run before it.

    Maintainer-only. Do not wire this to an HTTP route -- it is called from
    scripts/purge_user_data.py, which gates it behind an interactive
    confirmation.

    This covers the store ``STORAGE_BACKEND`` selects only. Two nearby surfaces
    are deliberately out of scope: dataset copies handed to the Asta workspaces
    bucket by the API's ``asta`` package belong to Asta once the session there
    has been started, and the metrics dashboard's derived job snapshot rebuilds
    itself by rescanning the job directories, so the subject's rows drop out of
    it on the next refresh with no maintenance here.

    Args:
        userid: User identifier (Auth0 ``sub``).
        config: Configuration (uses default if None).
        dry_run: If True, report what would be deleted without deleting it.

    Returns:
        Dictionary with keys:
        - userid: The subject purged
        - location: Root URI of the store operated on
        - dry_run: Whether this was a rehearsal
        - deleted_objects: Object keys deleted (or that would be)
        - deleted_bytes: Combined size of those objects
        - deleted_shared_run_ids: Shared-run index entries removed

    Raises:
        ValueError: If ``userid`` is empty or contains a path separator.
        StorageError: If deletion fails.
    """
    _validate_userid(userid)
    store, config = _store(config)
    user_prefix = keys.user_prefix(userid)

    deleted_objects: list[str] = []
    deleted_bytes = 0

    try:
        # Materialize the listing before deleting: a store is free to stream its
        # listing, and deleting out from under an open iterator is undefined.
        doomed = [(info.key, info.size or 0) for info in store.list(user_prefix)]
        for key, size in doomed:
            deleted_objects.append(key)
            deleted_bytes += size
            if not dry_run:
                store.delete(key)

        shared_run_ids = _shared_run_ids_for_user(store, userid)
        if not dry_run:
            for jobid in shared_run_ids:
                delete_shared_run_index(jobid, config)
    except Exception as e:
        raise StorageError(f"Failed to purge data for user {userid}: {e}") from e

    return {
        "userid": userid,
        "location": store.root_uri,
        "dry_run": dry_run,
        "deleted_objects": sorted(deleted_objects),
        "deleted_bytes": deleted_bytes,
        "deleted_shared_run_ids": shared_run_ids,
    }
