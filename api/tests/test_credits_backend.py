"""Tests for choosing a credits backend and the caller credentials passed to it.

The Asta backend itself is tested with the jobs package, where it lives.
"""

from types import SimpleNamespace

import pytest
from autodiscovery_jobs.credits.asta import asta_backend_from_env
from utils.auth.credentials import parse_caller_credentials
from utils.auth.models import AuthenticatedUser
from utils.credits_backend import (
    _build,
    asta_credits_start_date,
    backend_is_explicit,
    get_credits_backend,
)

ASTA_USER = "5f0c2a8e-1b7d-4c8e-9a51-3d2b6f0e7a14"


@pytest.fixture(autouse=True)
def _fresh_backends():
    _build.cache_clear()
    asta_backend_from_env.cache_clear()
    yield
    _build.cache_clear()
    asta_backend_from_env.cache_clear()


def test_backend_selection(monkeypatch):
    monkeypatch.delenv("CREDITS_BACKEND", raising=False)
    monkeypatch.delenv("CREDITS_ENABLED", raising=False)
    assert get_credits_backend().name == "none"
    monkeypatch.setenv("CREDITS_ENABLED", "true")
    assert get_credits_backend().name == "legacy"
    monkeypatch.setenv("CREDITS_BACKEND", "none")
    assert get_credits_backend().name == "none"
    monkeypatch.setenv("CREDITS_BACKEND", "bogus")
    with pytest.raises(ValueError):
        get_credits_backend()


@pytest.mark.parametrize(
    ("credits_backend", "explicit"),
    [(None, False), ("  ", False), ("legacy", True), ("asta", True)],
)
def test_the_backend_is_explicit_only_when_credits_backend_is_set(
    monkeypatch, credits_backend, explicit
):
    """The UI shows the credits-change banner only when this is true."""
    monkeypatch.setenv("CREDITS_ENABLED", "true")
    if credits_backend is None:
        monkeypatch.delenv("CREDITS_BACKEND", raising=False)
    else:
        monkeypatch.setenv("CREDITS_BACKEND", credits_backend)
    assert backend_is_explicit() is explicit


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), ("", None), (" 2027-01-12 ", "2027-01-12"), ("next month", None)],
)
def test_the_asta_credits_start_date_is_an_iso_date_or_nothing(monkeypatch, value, expected):
    """The banner names this date; a value it can't read falls back to "soon"."""
    if value is None:
        monkeypatch.delenv("ASTA_CREDITS_START_DATE", raising=False)
    else:
        monkeypatch.setenv("ASTA_CREDITS_START_DATE", value)
    assert asta_credits_start_date() == expected


def test_asta_backend_requires_the_credits_url(monkeypatch):
    monkeypatch.setenv("CREDITS_BACKEND", "asta")
    monkeypatch.delenv("ASTA_CREDITS_URL", raising=False)
    monkeypatch.setenv("ASTA_CREDITS_TOKEN", "unused")

    with pytest.raises(ValueError, match="requires ASTA_CREDITS_URL"):
        get_credits_backend()


def test_asta_backend_runs_without_a_service_token(monkeypatch):
    """The credits service has no token for us yet; the switch must not need one."""
    monkeypatch.setenv("CREDITS_BACKEND", "asta")
    monkeypatch.setenv("ASTA_CREDITS_URL", "https://credits")
    monkeypatch.delenv("ASTA_CREDITS_TOKEN", raising=False)

    backend = get_credits_backend()
    assert backend.name == "asta"
    assert backend.service_token is None


def test_caller_credentials_never_pass_on_a_relayed_bearer():
    def request(user):
        return SimpleNamespace(headers={"Authorization": "Bearer some-token"}, auth_user=user)

    relayed = AuthenticatedUser(sub="idp|1", relayed=True, account_id=ASTA_USER)
    assert parse_caller_credentials(request(relayed)) == (None, ASTA_USER)
    unnamed = AuthenticatedUser(sub="idp|1", relayed=True)
    assert parse_caller_credentials(request(unnamed)) == (None, None)
    direct = AuthenticatedUser(sub="idp|1", provider="auth0")
    assert parse_caller_credentials(request(direct)) == ("some-token", None)
    local = AuthenticatedUser(sub="file|1", provider="password_file")
    assert parse_caller_credentials(request(local)) == (None, None)
    assert parse_caller_credentials(request(None)) == (None, None)
