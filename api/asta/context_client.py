"""Client for the Asta context service (artifact storage + metadata).

The context service stores artifacts in the Asta workspace bucket and records a
metadata row for each, so objects are tracked rather than untracked blobs. Small
files go through the service; dataset files are copied into the bucket by
:mod:`asta.workspace` and then registered here with :func:`store_artifact_metadata`.

Auth is a static service API key sent as a bearer token (see the service's
`check_bearer_token` middleware). This is NOT the user's Auth0 token.
"""

import json
import logging
import os
from typing import NamedTuple

import requests

_log = logging.getLogger(__name__)

# Base URL of the deployed asta-context-service. Routes are mounted under /api.
ASTA_CONTEXT_SERVICE_URL = os.environ.get("ASTA_CONTEXT_SERVICE_URL", "")
# Shared service API key; sent as `Authorization: Bearer <key>`.
ASTA_CONTEXT_SERVICE_API_KEY = os.environ.get("ASTA_CONTEXT_SERVICE_API_KEY", "")

# The service rejects direct uploads above this size (use a presigned URL instead).
MAX_DIRECT_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


class StoredArtifact(NamedTuple):
    """An artifact stored through the context service."""

    artifact_id: str
    path: str  # gs:// URI of the stored object


class DatasetArtifact(NamedTuple):
    """A dataset file uploaded to the Asta workspace through the context service."""

    artifact_id: str
    name: str


def is_configured() -> bool:
    """Whether the Asta handoff is usable in this deployment.

    AutoDiscovery is open source and runs in deployments with no Asta backing
    it, so every entry point into the handoff is gated on this: the UI hides
    the feature and the API refuses the call rather than failing mid-flight.
    """
    return bool(ASTA_CONTEXT_SERVICE_URL and ASTA_CONTEXT_SERVICE_API_KEY)


def _base() -> str:
    if not ASTA_CONTEXT_SERVICE_URL:
        raise RuntimeError("ASTA_CONTEXT_SERVICE_URL is not configured")
    return f"{ASTA_CONTEXT_SERVICE_URL.rstrip('/')}/api"


def _headers() -> dict[str, str]:
    if not ASTA_CONTEXT_SERVICE_API_KEY:
        raise RuntimeError("ASTA_CONTEXT_SERVICE_API_KEY is not configured")
    return {"Authorization": f"Bearer {ASTA_CONTEXT_SERVICE_API_KEY}"}


def upload_json_artifact(
    owner_id: str,
    prefix: str,
    filename: str,
    content: dict,
    *,
    artifact_type: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    is_user_upload: bool = False,
) -> StoredArtifact:
    """Upload a small JSON artifact and record its metadata in one call.

    Uses POST /owners/{owner_id}/artifacts (direct upload, ≤ 10 MB). The service
    writes both the object and the metadata row, and returns the gs:// path.

    Args:
        owner_id: Asta user UUID (must be a valid UUID).
        prefix: Directory prefix under the owner folder (e.g. the thread_id).
        filename: File name including extension (e.g. "manifest.json").
        content: JSON-serializable dict to store as the file body.
        artifact_type: Optional type tag (e.g. "manifest").
        source: Optional source tag recorded on the artifact
        tags: Optional free-form tags.
        is_user_upload: Record the artifact as a user upload, which the service
            gives a retention period.

    Returns:
        The stored artifact's id and gs:// URI.

    Raises:
        requests.HTTPError: If the upload call fails.
        ValueError: If the serialized body exceeds the direct-upload limit.
    """
    body = json.dumps(content, indent=2)
    size = len(body.encode("utf-8"))
    if size > MAX_DIRECT_UPLOAD_BYTES:
        raise ValueError(
            f"Artifact {filename} is {size} bytes, exceeds the {MAX_DIRECT_UPLOAD_BYTES} "
            "byte direct-upload limit; a presigned-URL upload is required."
        )

    request_body: dict = {
        "filename": filename,
        "name": filename,
        "content_type": "application/json",
        "file_size_bytes": size,
        "file_content": body,
        "prefix": prefix,
        "artifact_type": artifact_type,
        "tags": tags or [],
        "is_user_upload": is_user_upload,
    }
    if source is not None:
        request_body["source"] = source
    resp = requests.post(
        f"{_base()}/owners/{owner_id}/artifacts",
        json=request_body,
        headers=_headers(),
        timeout=60,
    )
    if not resp.ok:
        _log.error(
            "context-service upload_artifact failed: status=%s body=%s",
            resp.status_code,
            resp.text,
        )
    resp.raise_for_status()
    data = resp.json()
    return StoredArtifact(artifact_id=data["artifact_id"], path=data["path"])


def store_artifact_metadata(
    owner_id: str,
    artifact_id: str,
    path: str,
    *,
    name: str | None = None,
    artifact_type: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    is_user_upload: bool = False,
) -> None:
    """Record the metadata row for a file already in the workspace bucket."""
    body: dict = {
        "path": path,
        "name": name,
        "artifact_type": artifact_type,
        "tags": tags or [],
        "is_user_upload": is_user_upload,
    }
    if source is not None:
        body["source"] = source
    resp = requests.put(
        f"{_base()}/owners/{owner_id}/artifacts/{artifact_id}/metadata",
        json=body,
        headers=_headers(),
        timeout=60,
    )
    if not resp.ok:
        _log.error(
            "context-service store metadata failed: status=%s body=%s",
            resp.status_code,
            resp.text,
        )
    resp.raise_for_status()


def add_artifact_to_thread(artifact_id: str, thread_id: str) -> None:
    """Map an artifact to an Asta thread so it is listed with the thread's artifacts."""
    resp = requests.post(
        f"{_base()}/artifacts/{artifact_id}/threads/{thread_id}",
        headers=_headers(),
        timeout=60,
    )
    if not resp.ok:
        _log.error(
            "context-service add-to-thread failed: artifact=%s thread=%s status=%s body=%s",
            artifact_id,
            thread_id,
            resp.status_code,
            resp.text,
        )
    resp.raise_for_status()
