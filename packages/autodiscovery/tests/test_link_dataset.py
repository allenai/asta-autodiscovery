"""Tests for link_dataset: a symlink where the platform allows one, else a hard link, else a copy.

Windows refuses symlinks without Developer Mode or an administrator token, so
the fallbacks are simulated here by making os.symlink (and os.link) raise.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest
from autodiscovery.dataset import link_dataset


def _refuse(*args, **kwargs):
    """Raise what Windows raises for a symlink without the privilege."""
    error = OSError(errno.EINVAL, "A required privilege is not held by the client")
    error.winerror = 1314
    raise error


def _refuse_hard_link(*args, **kwargs):
    raise OSError(errno.EXDEV, "Invalid cross-device link")


def _fail(*args, **kwargs):
    raise OSError(errno.EIO, "Input/output error")


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    path = tmp_path / "src" / "d.csv"
    path.parent.mkdir()
    path.write_text("a,b\n1,2\n")
    return path


def test_symlinks_when_allowed(tmp_path: Path, dataset: Path) -> None:
    dst = tmp_path / "d.csv"
    link_dataset(str(dataset), str(dst))
    assert dst.is_symlink()
    assert dst.read_text() == dataset.read_text()


def test_hard_links_without_symlink_rights(
    tmp_path: Path, dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "symlink", _refuse)
    dst = tmp_path / "d.csv"
    link_dataset(str(dataset), str(dst))
    assert not dst.is_symlink()
    assert os.path.samefile(dst, dataset)


def test_copies_when_no_link_is_possible(
    tmp_path: Path,
    dataset: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(os, "symlink", _refuse)
    monkeypatch.setattr(os, "link", _refuse_hard_link)
    dst = tmp_path / "d.csv"
    link_dataset(str(dataset), str(dst))
    assert not os.path.samefile(dst, dataset)
    assert dst.read_text() == dataset.read_text()
    # The message says why no link was made.
    assert "Invalid cross-device link" in capsys.readouterr().out


def test_copies_a_directory_without_symlink_rights(
    tmp_path: Path, dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "symlink", _refuse)
    dst = tmp_path / "linked"
    link_dataset(str(dataset.parent), str(dst))
    assert (dst / "d.csv").read_text() == dataset.read_text()


def test_an_existing_destination_is_an_error(tmp_path: Path, dataset: Path) -> None:
    dst = tmp_path / "d.csv"
    dst.write_text("other")
    with pytest.raises(FileExistsError):
        link_dataset(str(dataset), str(dst))
    assert dst.read_text() == "other"


@pytest.mark.parametrize("call", ["symlink", "link"])
def test_an_unexpected_error_is_raised_not_hidden_by_a_copy(
    tmp_path: Path, dataset: Path, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    if call == "link":
        monkeypatch.setattr(os, "symlink", _refuse)
    monkeypatch.setattr(os, call, _fail)
    dst = tmp_path / "d.csv"
    with pytest.raises(OSError, match="Input/output error"):
        link_dataset(str(dataset), str(dst))
    assert not dst.exists()


def test_copies_when_windows_gives_an_error_with_no_errno_of_its_own(
    tmp_path: Path, dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filesystem without hard links fails with ERROR_INVALID_FUNCTION, which is EINVAL."""

    def unsupported(*args, **kwargs):
        error = OSError(errno.EINVAL, "Incorrect function")
        error.winerror = 1
        raise error

    monkeypatch.setattr(os, "symlink", _refuse)
    monkeypatch.setattr(os, "link", unsupported)
    dst = tmp_path / "d.csv"
    link_dataset(str(dataset), str(dst))
    assert dst.read_text() == dataset.read_text()
