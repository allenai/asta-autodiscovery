"""Tests for check_code_execution, the trivial cell a run executes before any model call.

An environment that cannot run code used to fail each experiment in turn while
the search went on spending its budget. The check makes it fail the run at once.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from asta_sandbox import ExecutionError, ExecutionResult
from autodiscovery import agents
from autodiscovery.agents import CodeExecutionUnavailableError, check_code_execution


def test_passes_when_a_cell_runs_and_the_data_is_there(tmp_path: Path) -> None:
    (tmp_path / "d.csv").write_text("a,b\n1,2\n")
    check_code_execution("local", str(tmp_path), ["d.csv"], timeout=120)


def test_fails_when_a_dataset_is_missing(tmp_path: Path) -> None:
    with pytest.raises(CodeExecutionUnavailableError, match="d.csv"):
        check_code_execution("local", str(tmp_path), ["d.csv"], timeout=120)


class _FailingBackend:
    async def run_code(self, code: str, timeout_seconds: float | None = None):
        return ExecutionResult(
            stdout="",
            stderr="",
            success=False,
            rich_outputs=(),
            error=ExecutionError(etype="SyntaxError", evalue="(unicode error)", traceback=()),
        )


class _RaisingBackend:
    async def run_code(self, code: str, timeout_seconds: float | None = None):
        raise RuntimeError("uv is required for the process backend but was not found on PATH.")


@pytest.mark.parametrize(
    ("backend", "message"),
    [(_FailingBackend(), "unicode error"), (_RaisingBackend(), "uv is required")],
)
def test_fails_with_the_cell_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend, message: str
) -> None:
    monkeypatch.setattr(agents, "build_host_backend", lambda *_: backend)
    with pytest.raises(CodeExecutionUnavailableError, match=message):
        check_code_execution("process", str(tmp_path), [], timeout=120)
