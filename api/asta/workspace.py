"""Dataset handoff into the Asta workspace bucket.

The manifest and dataset metadata writes go through asta-context-service (see
:mod:`asta.context_client`) so they are tracked. This module copies the dataset
files into the bucket and registers each one with the service.

The destination is always GCS — it is Asta's workspace bucket, not ours — so this
is one of the few places that stays vendor-specific no matter which
``STORAGE_BACKEND`` holds the AD run data. The store does the transfer
(:meth:`~autodiscovery_jobs.storage.ObjectStore.export_to_gs`): server-side when
it is itself GCS, streamed otherwise.
"""

import logging
import os
import re
import uuid

from autodiscovery_jobs import keys
from autodiscovery_jobs.config import JobConfig
from autodiscovery_jobs.storage import get_store

from asta import context_client
from asta.context_client import DatasetArtifact

_log = logging.getLogger(__name__)

ASTA_BUCKET = os.environ.get("ASTA_BUCKET", "example-workspaces-project")

# What the context service accepts in a path segment (its route_utils._SEGMENT_RE).
_UNSAFE_SEGMENT_CHARS = re.compile(r"[^\w\-.]")


def _dataset_filename(key: str, source_prefix: str) -> str | None:
    """The filename of a run's dataset file, or None if the object isn't one.

    Skips the data/ folder itself, folder markers (keys ending in "/") and the
    .placeholder file AutoDiscovery creates to keep data/ in place.
    """
    relative = key[len(source_prefix) :]
    if not relative or relative.endswith("/") or relative == ".placeholder":
        return None
    return relative.rpartition("/")[2]


def _safe_segment(segment: str) -> str:
    """Replace characters the context service rejects (spaces, etc.) with "_"."""
    safe = _UNSAFE_SEGMENT_CHARS.sub("_", segment)
    return "_" if safe in ("", ".", "..") else safe


def copy_dataset_to_asta_workspace(
    ad_userid: str,
    ad_runid: str,
    user_uuid: str,
    ad_config: JobConfig,
    *,
    tags: list[str] | None = None,
) -> list[DatasetArtifact]:
    """Copy an AD run's dataset files into the Asta workspace and register them.

    Every file under users/{ad_userid}/jobs/{ad_runid}/data/ in the AD store is
    copied to owners/{user_uuid}/{artifact_id}/{filename} in ASTA_BUCKET, with a
    new artifact id per file, then a metadata row is recorded with the context
    service so it is a tracked artifact, marked as a user upload. When AD data
    already lives in GCS the copy is server-side.

    Sub-directories under data/ are not kept in the stored path. The service only
    accepts letters, digits, "_", "-" and "." in path segments, so other
    characters (spaces, etc.) become "_" in the stored filename; the original
    filename is kept as the artifact's name.

    Args:
        ad_userid: AD user identifier
        ad_runid: AD run/job identifier
        user_uuid: Asta user UUID
        ad_config: AD JobConfig (selects the source store)
        tags: Tags recorded on every dataset artifact

    Returns:
        One DatasetArtifact per copied file.

    Raises:
        StorageError: If the copy fails
        requests.HTTPError: If recording the metadata fails
    """
    source_store = get_store(ad_config)
    source_prefix = f"{keys.job_prefix(ad_userid, ad_runid)}data/"

    artifacts: list[DatasetArtifact] = []
    for info in source_store.list(source_prefix):
        original_name = _dataset_filename(info.key, source_prefix)
        if original_name is None:
            continue
        artifact_id = str(uuid.uuid4())
        dest_name = f"owners/{user_uuid}/{artifact_id}/{_safe_segment(original_name)}"
        uri = f"gs://{ASTA_BUCKET}/{dest_name}"
        source_store.export_to_gs(info.key, uri)

        context_client.store_artifact_metadata(
            user_uuid,
            artifact_id,
            dest_name,
            name=original_name,
            artifact_type="dataset",
            tags=tags,
            is_user_upload=True,
        )
        artifacts.append(DatasetArtifact(artifact_id=artifact_id, name=original_name))
        _log.info("Copied %s → %s (artifact %s)", source_store.uri(info.key), uri, artifact_id)

    return artifacts
