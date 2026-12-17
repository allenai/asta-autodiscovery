"""Tests for the Asta credits backend and its pricing."""

from unittest.mock import MagicMock

import pytest
from autodiscovery_jobs.credits.asta import (
    AstaCreditsBackend,
    asta_backend_from_env,
    asta_credits_for_experiments,
    credits_for_experiments,
)
from autodiscovery_jobs.credits.base import (
    Balance,
    CreditsAccountError,
    CreditsBackendError,
    InsufficientCreditsError,
)


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, 0), (1, 0), (4, 0), (5, 1), (14, 1), (15, 2), (25, 3), (500, 50)],
)
def test_asta_credits_for_experiments_rounds_half_up(n, expected):
    assert asta_credits_for_experiments(n) == expected


def _resp(status, body=None):
    r = MagicMock(status_code=status)
    r.json.return_value = body or {}
    return r


USER = _resp(200, {"user": {"uuid": "u-1"}})


def _credits(available, granted=1000, pending=0):
    consumed = granted - available - pending
    summary = {
        "credit_type": "general",
        "granted_credits": granted,
        "consumed_credits": consumed,
        "pending_credits": pending,
        "available_credits": available,
    }
    return {"user_uuid": "u-1", "grants": [], "credits": [summary]}


def _hold(request_id="r-1", status="active", expires_at="2999-01-01T00:00:00Z"):
    return _resp(200, {"request_id": request_id, "status": status, "expires_at": expires_at})


def _asta(*responses):
    session = MagicMock()
    session.request.side_effect = list(responses)
    backend = AstaCreditsBackend("https://nora", "https://credits", "svc", session=session)
    return backend, session


def test_asta_reserve_holds_estimate():
    backend, session = _asta(USER, _hold())
    res = backend.reserve("sub", "run", 25, "tok", None)
    assert res.reservation_id == "r-1" and res.credits == 3
    _, url = session.request.call_args.args
    assert url == "https://credits/v1/user/u-1/credits/general/reserve"
    assert session.request.call_args.kwargs["json"]["amount"] == 3


def test_asta_reserve_insufficient_maps_to_402_error():
    backend, _ = _asta(USER, _resp(402, {"available_credits": 1}))
    with pytest.raises(InsufficientCreditsError):
        backend.reserve("sub", "run", 50, "tok", None)


def test_asta_resolve_failure_fails_closed():
    backend, _ = _asta(_resp(500))
    with pytest.raises(CreditsBackendError):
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


@pytest.mark.parametrize(
    ("n", "per_credit", "expected"),
    [(0, 1, 0), (1, 1, 1), (37, 1, 37), (4, 10, 0), (5, 10, 1), (14, 10, 1), (15, 10, 2)],
)
def test_credits_for_experiments_covers_both_pricings(n, per_credit, expected):
    assert credits_for_experiments(n, per_credit) == expected


def test_asta_free_run_needs_a_positive_balance():
    backend, _ = _asta(
        USER,
        _resp(200, _credits(available=0)),
    )
    with pytest.raises(InsufficientCreditsError) as e:
        backend.reserve("sub", "run", 4, "tok", None)
    assert "Request more at https://nora" in e.value.message


def test_asta_free_run_with_credits_is_not_charged():
    backend, session = _asta(
        USER,
        _resp(200, _credits(available=1)),
    )
    res = backend.reserve("sub", "run", 4, "tok", None)
    assert res.reservation_id is None and res.credits == 0
    _, url = session.request.call_args.args
    assert url == "https://credits/v1/user/u-1/credits"  # a balance read, never a reserve


def test_asta_reserve_uses_a_fresh_request_id_per_submission():
    backend, session = _asta(USER, _hold(), USER, _hold())
    backend.reserve("google-oauth2|1", "run", 25, "tok", None)
    first = session.request.call_args.kwargs["json"]["request_id"]
    backend.reserve("google-oauth2|1", "run", 25, "tok", None)
    second = session.request.call_args.kwargs["json"]["request_id"]
    assert first != second
    assert first.startswith("autodiscovery-run-") and "|" not in first


@pytest.mark.parametrize(
    "replay",
    [
        _hold(status="consumed"),
        _hold(status="released"),
        _hold(status="active", expires_at="2000-01-01T00:00:00Z"),
    ],
)
def test_asta_reserve_refuses_a_replayed_reservation(replay):
    backend, _ = _asta(USER, replay)
    with pytest.raises(CreditsBackendError):
        backend.reserve("sub", "run", 25, "tok", None)


def test_asta_settle_of_an_expired_hold_is_done_and_uncharged():
    backend, _ = _asta(_resp(400, {"error": "invalid_reservation_state"}))
    backend.settle({"credits_reservation_id": "r-1", "credits_reserved": 2}, 40)


def test_asta_settle_fails_on_an_unknown_reservation():
    backend, _ = _asta(_resp(404, {"error": "reservation_not_found"}))
    with pytest.raises(CreditsBackendError):
        backend.settle({"credits_reservation_id": "r-1", "credits_reserved": 2}, 40)


def test_asta_refused_sign_in_is_an_account_error():
    """Nora rejecting the caller is not an outage: retrying won't help, so say so."""
    backend, _ = _asta(_resp(401))
    with pytest.raises(CreditsAccountError) as e:
        backend.balance("sub", "tok", None)
    assert "https://nora" in e.value.user_message


def test_asta_balance_names_the_asta_user():
    backend, _ = _asta(USER, _resp(200, _credits(available=7)))
    assert backend.balance("sub", "tok", None) == Balance(1000, 993, 0, 7, account_id="u-1")


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("https://asta.example", "wss://asta.example/api/graphql/subscriptions"),
        ("http://localhost:8080/", "ws://localhost:8080/api/graphql/subscriptions"),
    ],
)
def test_asta_live_updates_url_is_on_the_asta_host(base, expected):
    assert AstaCreditsBackend(base, "https://credits", "svc").live_updates_url == expected


def test_asta_live_updates_can_be_turned_off():
    assert (
        AstaCreditsBackend("https://a", "https://c", "s", live_updates=False).live_updates_url
        is None
    )


ASTA_USER = "5f0c2a8e-1b7d-4c8e-9a51-3d2b6f0e7a14"


def test_asta_uses_the_account_an_upstream_names_without_resolving():
    backend, session = _asta(_resp(200, _credits(available=5)))
    balance = backend.balance("sub", None, None, account_id=ASTA_USER)
    assert balance.available == 5 and balance.account_id == ASTA_USER
    session.request.assert_called_once()
    _, url = session.request.call_args.args
    assert url == f"https://credits/v1/user/{ASTA_USER}/credits"


def test_asta_reserve_holds_on_the_named_account():
    backend, session = _asta(_hold())
    backend.reserve("sub", "run", 25, None, None, account_id=ASTA_USER)
    session.request.assert_called_once()
    _, url = session.request.call_args.args
    assert url == f"https://credits/v1/user/{ASTA_USER}/credits/general/reserve"


@pytest.mark.parametrize("account_id", [None, "", "not-an-asta-user"])
def test_asta_with_no_token_and_no_usable_account_is_an_account_error(account_id):
    """A relayed request the upstream named no Asta user for, or one that isn't a user id."""
    backend, session = _asta()
    with pytest.raises(CreditsAccountError) as e:
        backend.reserve("sub", "run", 25, None, None, account_id=account_id)
    assert "https://nora" in e.value.user_message
    session.request.assert_not_called()


@pytest.mark.parametrize("count", [4, 25])
def test_bad_credits_service_json_errors_are_fail_closed(count):
    bad_response = _resp(200)
    bad_response.json.side_effect = ValueError("malformed JSON")
    backend, _ = _asta(USER, bad_response)

    with pytest.raises(CreditsBackendError, match="invalid JSON"):
        backend.reserve("sub", "run", count, "tok", None)


def test_the_service_token_is_sent_as_a_bearer():
    backend, session = _asta(_resp(200))
    backend.release({"credits_reservation_id": "r-1"}, reason="test")
    assert session.request.call_args.kwargs["headers"] == {"Authorization": "Bearer svc"}


@pytest.mark.parametrize("token", [None, ""])
def test_without_a_service_token_requests_carry_no_authorization(token):
    """The credits service accepts unauthenticated callers until it enforces tokens."""
    session = MagicMock()
    session.request.return_value = _resp(200)
    backend = AstaCreditsBackend("https://nora", "https://credits", token, session=session)
    backend.release({"credits_reservation_id": "r-1"}, reason="test")
    assert session.request.call_args.kwargs["headers"] == {}


@pytest.fixture
def asta_env(monkeypatch):
    for var in (
        "ASTA_CREDITS_TOKEN",
        "ASTA_CREDITS_RESERVATION_TTL_SECONDS",
        "ASTA_CREDITS_LIVE_URL",
        "ASTA_MORE_CREDITS_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ASTA_CREDITS_URL", "https://credits")
    monkeypatch.setenv("ASTA_BASE_URL", "https://nora")
    asta_backend_from_env.cache_clear()
    yield monkeypatch
    asta_backend_from_env.cache_clear()


def test_the_backend_from_env_needs_only_the_credits_url(asta_env):
    backend = asta_backend_from_env()
    assert backend.credits_base_url == "https://credits"
    assert backend.service_token is None
    assert backend.reservation_ttl_seconds == 7 * 24 * 3600


def test_the_backend_from_env_uses_the_token_when_set(asta_env):
    asta_env.setenv("ASTA_CREDITS_TOKEN", " svc-jwt ")
    assert asta_backend_from_env().service_token == "svc-jwt"


def test_the_backend_from_env_requires_the_credits_url(asta_env):
    asta_env.delenv("ASTA_CREDITS_URL")
    with pytest.raises(ValueError, match="requires ASTA_CREDITS_URL"):
        asta_backend_from_env()


def test_the_backend_from_env_rejects_a_non_positive_ttl(asta_env):
    asta_env.setenv("ASTA_CREDITS_RESERVATION_TTL_SECONDS", "0")
    with pytest.raises(ValueError, match="must be positive"):
        asta_backend_from_env()
