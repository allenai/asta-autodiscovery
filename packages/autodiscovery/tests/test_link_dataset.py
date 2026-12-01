"""Tests for link_dataset: a symlink where the platform allows one, else a hard link, else a copy.

Windows refuses symlinks without Developer Mode or an administrator token, so
the fallbacks are simulated here by making os.symlink (and os.link) raise.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from autodiscovery.dataset import link_dataset


def _refuse(*args, **kwargs):
    raise OSError(1314, "A required privilege is not held by the client")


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
    tmp_path: Path, dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "symlink", _refuse)
    monkeypatch.setattr(os, "link", _refuse)
    dst = tmp_path / "d.csv"
    link_dataset(str(dataset), str(dst))
    assert not os.path.samefile(dst, dataset)
    assert dst.read_text() == dataset.read_text()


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
