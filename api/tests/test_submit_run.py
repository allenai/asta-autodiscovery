"""Run submission and cancellation at the API boundary."""

from unittest.mock import MagicMock, patch

import pytest

# Flask is an api/ dependency, not a workspace one: `make test` layers in
# api/requirements.txt, but a bare `uv run pytest` skips this module.
flask = pytest.importorskip("flask")

from autodiscovery_jobs import JobManager  # noqa: E402
from runs import runs_api  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A runs API for the single local user, on a local store under ``tmp_path``."""
    monkeypatch.setenv("AUTH_PROVIDER", "none")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("JOB_BACKEND", "docker")
    monkeypatch.setenv("AUTODISCOVERY_IMAGE", "autodiscovery:test")
    app = flask.Flask(__name__)
    app.register_blueprint(runs_api.create(), url_prefix="/api/runs")
    return app.test_client()


def test_submit_without_an_experiment_count_is_a_bad_request(client):
    """A validation BadRequest is the client's error, not the catch-all's 500."""
    manager = JobManager()
    manager.create_job("local", "run-1")
    manager.upload_metadata("local", "run-1", {"name": "No count", "datasets": []})

    response = client.post("/api/runs/submit", json={"runid": "run-1", "userid": "local"})

    assert response.status_code == 400
    assert "Number of Experiments" in response.get_json()["error"]


def test_a_stored_warmstart_path_is_not_passed_to_the_job(client, tmp_path):
    """warmstart_experiments names a path on the job's filesystem: the API never forwards it."""
    manager = JobManager()
    manager.create_job("local", "run-1")
    (tmp_path / "data.csv").write_text("a\n1\n")
    manager.upload_dataset("local", "run-1", str(tmp_path / "data.csv"))
    manager.upload_metadata(
        "local",
        "run-1",
        {
            "name": "Seeded",
            "datasets": [{"name": "data.csv"}],
            "n_experiments": 4,
            "warmstart_experiments": "/somewhere/seeds.json",
            "n_warmstart": 2,
        },
    )

    with (
        patch.object(runs_api, "validate_experiment_count"),
        patch.object(JobManager, "run_job", return_value="exec-1") as run_job,
    ):
        client.post("/api/runs/submit", json={"runid": "run-1"})

    run_job.assert_called_once()
    assert "warmstart_experiments" not in run_job.call_args.kwargs
    assert run_job.call_args.kwargs["n_warmstart"] == 2


def test_a_run_is_submitted_only_once(client, tmp_path):
    """A second submit of a started run is refused, so it neither relaunches nor re-holds."""
    manager = JobManager()
    manager.create_job("local", "run-1")
    (tmp_path / "data.csv").write_text("a\n1\n")
    manager.upload_dataset("local", "run-1", str(tmp_path / "data.csv"))
    manager.upload_metadata(
        "local", "run-1", {"name": "Once", "datasets": [{"name": "data.csv"}], "n_experiments": 4}
    )

    with patch.object(JobManager, "run_job", return_value="exec-1") as run_job:
        first = client.post("/api/runs/submit", json={"runid": "run-1"})
        second = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert first.status_code == 200
    assert second.status_code == 409
    run_job.assert_called_once()


def _submittable(tmp_path, runid="run-1"):
    manager = JobManager()
    manager.create_job("local", runid)
    (tmp_path / "data.csv").write_text("a\n1\n")
    manager.upload_dataset("local", runid, str(tmp_path / "data.csv"))
    manager.upload_metadata(
        "local", runid, {"name": "Paid", "datasets": [{"name": "data.csv"}], "n_experiments": 25}
    )


def test_a_held_run_is_indexed_for_settlement(client, tmp_path):
    """The settlement sweep finds a run's hold through the index, not by reading every run."""
    from autodiscovery_jobs.credits.base import Reservation
    from autodiscovery_jobs.persistence import list_credit_hold_index

    _submittable(tmp_path)
    backend = MagicMock(name="asta")
    backend.reserve.return_value = Reservation("r-1", 3, "asta")

    with (
        patch.object(runs_api, "get_credits_backend", return_value=backend),
        patch.object(JobManager, "run_job", return_value="exec-1"),
    ):
        response = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert response.status_code == 200
    assert [e["runid"] for e in list_credit_hold_index()] == ["run-1"]


def test_an_unrecognized_credits_account_is_a_403_with_the_reason(client, tmp_path):
    from autodiscovery_jobs.credits.base import CreditsAccountError

    _submittable(tmp_path)
    backend = MagicMock(name="asta")
    backend.reserve.side_effect = CreditsAccountError("resolve 401", user_message="Sign in to Asta")

    with (
        patch.object(runs_api, "get_credits_backend", return_value=backend),
        patch.object(JobManager, "run_job") as run_job,
    ):
        response = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert response.status_code == 403
    assert response.get_json()["error"] == "Sign in to Asta"
    run_job.assert_not_called()


def test_cancellation_succeeds_when_saving_settlement_fails(client, caplog):
    from autodiscovery_jobs.credits import settlement
    from autodiscovery_jobs.credits.base import Reservation
    from autodiscovery_jobs.persistence import list_credit_hold_index, write_credit_hold_index
    from autodiscovery_jobs.run_details import get_run_details, update_run_details

    hold = Reservation(reservation_id="r-1", credits=3, backend="asta").to_metadata()
    details = update_run_details(
        "local", "run-1", {"execution_id": "exec-1", "status": "RUNNING", "credits": hold}
    )
    write_credit_hold_index("run-1", "local", details.created_at)
    backend = MagicMock()
    job_backend = MagicMock()
    job_backend.get_job_status.return_value = {"phase": "CANCELLED"}
    with (
        patch.object(JobManager, "cancel_job") as cancel_job,
        patch.object(settlement, "get_backend", return_value=job_backend),
        patch.object(settlement, "backend_for_run", return_value=backend),
    ):
        with patch.object(settlement, "update_run_details", side_effect=OSError("write failed")):
            response = client.post("/api/runs/local/run-1/cancel")

        assert response.status_code == 200
        assert get_run_details("local", "run-1").status == "CANCELLED"
        assert [entry["runid"] for entry in list_credit_hold_index()] == ["run-1"]
        assert "Credit settlement on status check failed for local/run-1" in caplog.text
        assert settlement.sweep_open_holds()["settled"] == 1

    cancel_job.assert_called_once_with("exec-1")
    assert list_credit_hold_index() == []


def test_submit_persists_a_recoverable_hold_when_writing_run_details_fails(client, tmp_path):
    from autodiscovery_jobs.credits import settlement
    from autodiscovery_jobs.credits.base import Reservation
    from autodiscovery_jobs.persistence import list_credit_hold_index
    from autodiscovery_jobs.run_details import get_run_details

    _submittable(tmp_path)
    backend = MagicMock(name="asta")
    hold = Reservation("r-1", 3, "asta")
    backend.reserve.return_value = hold

    def launch(*args, **kwargs):
        assert settlement.sweep_open_holds()["open"] == 1
        assert [entry["runid"] for entry in list_credit_hold_index()] == ["run-1"]
        assert client.post("/api/runs/submit", json={"runid": "run-1"}).status_code == 409
        return "exec-1"

    with (
        patch.object(runs_api, "get_credits_backend", return_value=backend),
        patch.object(runs_api, "update_run_details", side_effect=OSError("write failed")),
        patch.object(JobManager, "run_job", side_effect=launch) as run_job,
    ):
        first = client.post("/api/runs/submit", json={"runid": "run-1"})
        second = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert first.status_code == 200
    assert second.status_code == 409
    run_job.assert_called_once()
    backend.reserve.assert_called_once()
    backend.release.assert_not_called()
    details = get_run_details("local", "run-1")
    assert details.execution_id == "exec-1"
    assert details.credits == hold.to_metadata()
    assert [entry["runid"] for entry in list_credit_hold_index()] == ["run-1"]


def test_failed_release_preserves_launch_error_and_allows_retry(client, tmp_path):
    from autodiscovery_jobs.credits.base import CreditsBackendError, Reservation

    _submittable(tmp_path)
    backend = MagicMock(name="asta")
    backend.reserve.return_value = Reservation("r-1", 3, "asta")
    backend.release.side_effect = CreditsBackendError("release failed")

    with (
        patch.object(runs_api, "get_credits_backend", return_value=backend),
        patch.object(JobManager, "run_job", side_effect=[RuntimeError("launch failed"), "exec-1"]),
    ):
        failed = client.post("/api/runs/submit", json={"runid": "run-1"})
        retry = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert failed.status_code == 500
    assert failed.get_json()["error"] == "launch failed"
    assert retry.status_code == 200
    backend.release.assert_called_once()


def test_cancellation_settles_after_the_execution_stops(client):
    from autodiscovery_jobs.credits import settlement
    from autodiscovery_jobs.credits.base import Reservation
    from autodiscovery_jobs.persistence import write_credit_hold_index
    from autodiscovery_jobs.run_details import update_run_details

    hold = Reservation("r-1", 3, "asta").to_metadata()
    details = update_run_details(
        "local", "run-1", {"execution_id": "exec-1", "status": "RUNNING", "credits": hold}
    )
    write_credit_hold_index("run-1", "local", details.created_at)
    backend = MagicMock()
    job_backend = MagicMock()
    job_backend.get_job_status.return_value = {"phase": "RUNNING"}

    with (
        patch.object(JobManager, "cancel_job"),
        patch.object(settlement, "get_backend", return_value=job_backend),
        patch.object(settlement, "backend_for_run", return_value=backend),
    ):
        response = client.post("/api/runs/local/run-1/cancel")
        assert response.status_code == 200
        backend.settle.assert_not_called()

        job_backend.get_job_status.return_value = {"phase": "CANCELLED"}
        assert settlement.sweep_open_holds()["settled"] == 1
        backend.settle.assert_called_once_with(hold, 0)


def test_submit_does_not_launch_when_the_hold_cannot_be_indexed(client, tmp_path):
    from autodiscovery_jobs.credits import settlement
    from autodiscovery_jobs.credits.base import Reservation

    _submittable(tmp_path)
    backend = MagicMock(name="asta")
    hold = Reservation("r-1", 3, "asta")
    backend.reserve.return_value = hold

    with (
        patch.object(runs_api, "get_credits_backend", return_value=backend),
        patch.object(settlement, "write_credit_hold_index", side_effect=OSError("write failed")),
        patch.object(JobManager, "run_job") as run_job,
    ):
        response = client.post("/api/runs/submit", json={"runid": "run-1"})

    assert response.status_code == 503
    run_job.assert_not_called()
    backend.release.assert_called_once_with(
        hold.to_metadata(), reason="autodiscovery submit failed"
    )
