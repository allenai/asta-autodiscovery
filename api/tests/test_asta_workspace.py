from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("flask")

from asta import workspace  # noqa: E402

PREFIX = "users/u1/jobs/r1/data/"


def test_copy_dataset_registers_each_file_as_an_artifact():
    store = MagicMock()
    store.list.return_value = [
        SimpleNamespace(key=PREFIX),
        SimpleNamespace(key=f"{PREFIX}.placeholder"),
        SimpleNamespace(key=f"{PREFIX}nested/my data.csv"),
    ]
    store.uri.side_effect = lambda key: f"gs://ad/{key}"

    with (
        patch.object(workspace, "get_store", return_value=store),
        patch.object(workspace, "ASTA_BUCKET", "asta-ws"),
        patch.object(workspace.context_client, "store_artifact_metadata") as store_metadata,
    ):
        artifacts = workspace.copy_dataset_to_asta_workspace("u1", "r1", "owner-uuid", MagicMock())

    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.name == "my data.csv"

    dest = f"owners/owner-uuid/{artifact.artifact_id}/my_data.csv"
    store.export_to_gs.assert_called_once_with(
        f"{PREFIX}nested/my data.csv", f"gs://asta-ws/{dest}"
    )
    store_metadata.assert_called_once_with(
        "owner-uuid",
        artifact.artifact_id,
        dest,
        name="my data.csv",
        artifact_type="dataset",
        tags=None,
        is_user_upload=True,
    )
