"""Settling credits holds: the open-hold index, the scheduled sweep, and the API paths."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from autodiscovery_jobs import JobConfig, keys
from autodiscovery_jobs.credits import settlement
from autodiscovery_jobs.credits.asta import asta_backend_from_env
from autodiscovery_jobs.credits.base import CreditsBackendError
from autodiscovery_jobs.persistence import list_credit_hold_index, write_credit_hold_index
from autodiscovery_jobs.run_details import get_run_details, update_run_details
from autodiscovery_jobs.storage import get_store

HOLD = {"credits_backend": "asta", "credits_reservation_id": "r-1", "credits_reserved": 3}
NOW = datetime.now(UTC).isoformat()


@pytest.fixture(autouse=True)
def local_store(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    return get_store(JobConfig.from_env())


@pytest.fixture
def backend():
    fake = MagicMock()
    with patch.object(settlement, "backend_for_run", return_value=fake):
        yield fake


def _run(store, runid, status, credits=HOLD, results=0, indexed=True, held_at=NOW):
    update_run_details("u", runid, {"status": status, "credits": dict(credits)})
    for i in range(results):
        store.write_text(keys.job_key("u", runid, f"output/mcts_node_2_{i}.json"), "{}")
    if indexed:
        write_credit_hold_index(runid, "u", held_at)


def _indexed():
    return {e["runid"] for e in list_credit_hold_index()}


def test_the_sweep_settles_finished_runs_and_leaves_running_ones(local_store, backend):
    _run(local_store, "done", "SUCCEEDED", results=2)
    _run(local_store, "busy", "RUNNING")

    counts = settlement.sweep_open_holds()

    assert counts == {"open": 2, "settled": 1, "running": 1, "failed": 0, "dropped": 0}
    backend.settle.assert_called_once_with(HOLD, 2)
    assert get_run_details("u", "done").credits["credits_settled_at"]
    assert get_run_details("u", "busy").credits == HOLD
    assert _indexed() == {"busy"}


def test_the_sweep_reads_only_indexed_runs(local_store, backend):
    _run(local_store, "unindexed", "SUCCEEDED", indexed=False)

    assert settlement.sweep_open_holds()["open"] == 0
    backend.settle.assert_not_called()


def test_a_failed_settlement_is_retried_on_the_next_sweep(local_store, backend):
    _run(local_store, "done", "FAILED")
    backend.settle.side_effect = CreditsBackendError("credits service down")

    assert settlement.sweep_open_holds()["failed"] == 1
    assert _indexed() == {"done"}
    assert not get_run_details("u", "done").credits.get("credits_settled_at")


def test_an_entry_is_dropped_once_its_hold_has_expired(local_store, backend):
    old = (datetime.now(UTC) - timedelta(days=9)).isoformat()
    _run(local_store, "stuck", "RUNNING", held_at=old)
    _run(local_store, "recent", "RUNNING")

    counts = settlement.sweep_open_holds(stale_after=timedelta(days=8))

    assert counts["dropped"] == 1 and counts["running"] == 1
    assert _indexed() == {"recent"}
    backend.settle.assert_not_called()


def test_an_already_settled_run_just_leaves_the_index(local_store, backend):
    _run(local_store, "done", "SUCCEEDED", credits={**HOLD, "credits_settled_at": NOW})

    assert settlement.sweep_open_holds()["settled"] == 1
    backend.settle.assert_not_called()
    assert _indexed() == set()


def test_a_status_check_settles_a_run_that_has_ended(local_store, backend):
    _run(local_store, "done", "SUCCEEDED", results=1)

    settlement.settle_if_finished("u", "done", get_run_details("u", "done"))

    backend.settle.assert_called_once_with(HOLD, 1)
    assert _indexed() == set()


def test_a_status_check_leaves_a_running_run_alone(local_store, backend):
    _run(local_store, "busy", "RUNNING")

    settlement.settle_if_finished("u", "busy", get_run_details("u", "busy"))

    backend.settle.assert_not_called()
    assert _indexed() == {"busy"}


def test_only_external_holds_are_indexed(local_store):
    settlement.record_hold(
        "u", "legacy", {"credits_backend": "legacy", "credits_reservation_id": None}
    )
    settlement.record_hold("u", "free", {})
    settlement.record_hold("u", "asta", HOLD)

    assert _indexed() == {"asta"}


def test_the_sweep_keeps_open_holds_for_different_users_with_the_same_run_id(local_store, backend):
    local_store.write_text(
        "index/credit-holds/shared-id",
        json.dumps({"runid": "shared-id", "userid": "u", "held_at": NOW}),
    )
    _run(local_store, "shared-id", "SUCCEEDED")
    update_run_details("other", "shared-id", {"status": "RUNNING", "credits": HOLD})
    write_credit_hold_index("shared-id", "other", NOW)

    assert settlement.sweep_open_holds()["settled"] == 1
    assert [entry["userid"] for entry in list_credit_hold_index()] == ["other"]
    backend.settle.assert_called_once()


def test_holds_settle_with_the_asta_backend_whether_or_not_it_is_named(monkeypatch):
    monkeypatch.setenv("ASTA_CREDITS_URL", "https://credits")
    asta_backend_from_env.cache_clear()
    try:
        assert settlement.backend_for_run(HOLD).name == "asta"
        assert settlement.backend_for_run({"credits_reservation_id": "r-1"}).name == "asta"
    finally:
        asta_backend_from_env.cache_clear()


def test_a_hold_from_another_backend_is_not_settled():
    with pytest.raises(CreditsBackendError):
        settlement.backend_for_run({"credits_backend": "other", "credits_reservation_id": "r-1"})
