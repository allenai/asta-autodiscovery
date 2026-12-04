"""Tests for the pluggable credits backends."""

from unittest.mock import MagicMock

import pytest
from utils import credits_backend as cb
from utils.credits import InsufficientCreditsError


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, 0), (1, 0), (4, 0), (5, 1), (14, 1), (15, 2), (25, 3), (500, 50)],
)
def test_asta_credits_for_experiments_rounds_half_up(n, expected):
    assert cb.asta_credits_for_experiments(n) == expected


def _resp(status, body=None):
    r = MagicMock(status_code=status)
    r.json.return_value = body or {}
    return r


def _asta(*responses):
    session = MagicMock()
    session.request.side_effect = list(responses)
    backend = cb.AstaCreditsBackend("https://nora", "https://credits", "svc", session=session)
    return backend, session


def test_backend_selection(monkeypatch):
    cb._build.cache_clear()
    monkeypatch.delenv("CREDITS_BACKEND", raising=False)
    monkeypatch.delenv("CREDITS_ENABLED", raising=False)
    assert cb.get_credits_backend().name == "none"
    monkeypatch.setenv("CREDITS_ENABLED", "true")
    assert cb.get_credits_backend().name == "legacy"
    monkeypatch.setenv("CREDITS_BACKEND", "none")
    assert cb.get_credits_backend().name == "none"
    monkeypatch.setenv("CREDITS_BACKEND", "bogus")
    with pytest.raises(ValueError):
        cb.get_credits_backend()


def test_asta_free_run_resolves_user_without_reserving():
    backend, session = _asta(_resp(200, {"user_uuid": "u-1"}))
    res = backend.reserve("sub", "run", 4, "tok", None)
    assert res.reservation_id is None and res.credits == 0
    assert session.request.call_count == 1  # signup grant still ensured


def test_asta_reserve_holds_estimate():
    backend, session = _asta(_resp(200, {"user_uuid": "u-1"}), _resp(200, {"request_id": "r-1"}))
    res = backend.reserve("sub", "run", 25, "tok", None)
    assert res.reservation_id == "r-1" and res.credits == 3
    _, url = session.request.call_args.args
    assert url == "https://credits/v1/user/u-1/credits/general/reserve"
    assert session.request.call_args.kwargs["json"]["amount"] == 3


def test_asta_reserve_insufficient_maps_to_402_error():
    backend, _ = _asta(_resp(200, {"user_uuid": "u-1"}), _resp(402, {"available_credits": 1}))
    with pytest.raises(InsufficientCreditsError):
        backend.reserve("sub", "run", 50, "tok", None)


def test_asta_resolve_failure_fails_closed():
    backend, _ = _asta(_resp(500))
    with pytest.raises(cb.CreditsBackendError):
        backend.reserve("sub", "run", 50, "tok", None)


def test_asta_settle_consumes_actual_capped_at_hold():
    backend, session = _asta(_resp(200))
    backend.settle({"credits_reservation_id": "r-1", "credits_reserved": 2}, 40)
    _, url = session.request.call_args.args
    assert url == "https://credits/v1/reservation/r-1/consume"
    assert session.request.call_args.kwargs["json"] == {"amount": 2}


def test_asta_settle_zero_charge_releases():
    backend, session = _asta(_resp(200))
    backend.settle({"credits_reservation_id": "r-1", "credits_reserved": 2}, 3)
    _, url = session.request.call_args.args
    assert url == "https://credits/v1/reservation/r-1/release"


def test_asta_settle_is_noop_once_settled():
    backend, session = _asta()
    backend.settle({"credits_reservation_id": "r-1", "credits_settled_at": "x"}, 30)
    session.request.assert_not_called()
