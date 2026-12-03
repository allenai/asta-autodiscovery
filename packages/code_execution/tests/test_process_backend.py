from __future__ import annotations

from pathlib import Path

import pytest
from code_execution import ProcessIPythonBackend, process_backend


@pytest.fixture
def sandbox_backend(tmp_path: Path) -> ProcessIPythonBackend:
    """Backend with a sandbox venv in a temp directory."""
    return ProcessIPythonBackend(
        sandbox_venv_path=str(tmp_path / "sandbox_venv"),
        packages=["numpy"],  # minimal set for faster tests
    )


def test_basic_cell_execution(sandbox_backend: ProcessIPythonBackend) -> None:
    result = sandbox_backend.run_cell("print('hello')")
    assert result["success"] is True
    assert "hello" in result["stdout"]


def test_cwd_and_env(tmp_path: Path) -> None:
    work_dir = tmp_path / "workdir"
    work_dir.mkdir()
    backend = ProcessIPythonBackend(
        cwd=str(work_dir),
        env={"PROC_TEST_VAR": "42"},
        sandbox_venv_path=str(tmp_path / "sandbox_venv"),
        packages=[],
    )
    result = backend.run_cell(
        "import os\nprint(os.getcwd())\nprint(os.environ.get('PROC_TEST_VAR'))"
    )
    assert result["success"] is True
    lines = [line.strip() for line in result["stdout"].splitlines() if line.strip()]
    assert lines[0] == str(work_dir)
    assert lines[1] == "42"


def test_error_handling(sandbox_backend: ProcessIPythonBackend) -> None:
    result = sandbox_backend.run_cell("raise ValueError('boom')")
    assert result["success"] is False
    assert result["error"]["type"] == "ValueError"
    assert "boom" in result["error"]["message"]


def test_timeout(sandbox_backend: ProcessIPythonBackend) -> None:
    result = sandbox_backend.run_cell("import time; time.sleep(60)", timeout_s=1)
    assert result["success"] is False
    assert result["error"]["type"] == "TimeoutError"


def test_isolation_from_host(sandbox_backend: ProcessIPythonBackend) -> None:
    """Verify that the subprocess doesn't share state with the host process."""
    sandbox_backend.run_cell("_test_isolation_var = 123")
    result = sandbox_backend.run_cell("print(_test_isolation_var)")
    assert result["success"] is False


def test_sandbox_has_expected_packages(sandbox_backend: ProcessIPythonBackend) -> None:
    """Verify that the sandbox venv contains packages installed at init."""
    result = sandbox_backend.run_cell("import numpy; print(numpy.__version__)")
    assert result["success"] is True
    assert result["stdout"].strip()  # should print a version string


def test_pip_install_does_not_affect_subsequent_cells(tmp_path: Path) -> None:
    """Verify that per-process pip installs are isolated and don't leak."""
    backend = ProcessIPythonBackend(
        sandbox_venv_path=str(tmp_path / "sandbox_venv"),
        packages=[],
    )
    # Install a small package in one cell via the install-package script
    result = backend.run_cell(
        "import shutil\n"
        "import subprocess\n"
        "subprocess.check_call([shutil.which('install-package'), 'six'])\n"
        "import six\n"
        "print(six.__version__)"
    )
    assert result["success"] is True

    # Next cell should NOT see the package (per-process temp dir was cleaned up)
    result2 = backend.run_cell(
        "try:\n    import six\n    print('FOUND')\nexcept ImportError:\n    print('NOT_FOUND')\n"
    )
    assert result2["success"] is True
    assert "NOT_FOUND" in result2["stdout"]


def test_sandbox_python_is_not_host_python(tmp_path: Path) -> None:
    """The sandbox python should be different from sys.executable."""
    import sys

    backend = ProcessIPythonBackend(
        sandbox_venv_path=str(tmp_path / "sandbox_venv"),
        packages=[],
    )
    result = backend.run_cell("import sys; print(sys.executable)")
    assert result["success"] is True
    sandbox_py = result["stdout"].strip()
    assert sandbox_py != sys.executable
    assert "sandbox_venv" in sandbox_py


def test_explicit_env_overrides_the_inherited_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cell inherits the job environment, with `env=` applied on top of it."""
    monkeypatch.setenv("PROC_TEST_VAR", "dummy-inherited")
    backend = ProcessIPythonBackend(
        env={"PROC_TEST_VAR": "dummy-explicit"},
        sandbox_venv_path=str(tmp_path / "sandbox_venv"),
        packages=[],
    )

    result = backend.run_cell("import os\nprint(os.environ.get('PROC_TEST_VAR'))")

    assert result["success"] is True
    assert "dummy-explicit" in result["stdout"]


def test_venv_layout_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(process_backend, "_WINDOWS", True)
    venv = Path("venv")
    assert process_backend._venv_python(venv) == venv / "Scripts" / "python.exe"


def test_venv_layout_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(process_backend, "_WINDOWS", False)
    venv = Path("venv")
    assert process_backend._venv_python(venv) == venv / "bin" / "python"


def test_install_script_on_windows_is_a_batch_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_backend, "_WINDOWS", True)
    install = process_backend._pip_install(None, Path(r"C:\venv\Scripts\python.exe"))
    process_backend._write_install_script(str(tmp_path), install, r"C:\cell\lib")
    (script,) = tmp_path.iterdir()
    assert script.name == "install-package.cmd"
    assert script.read_text() == (
        '@"C:\\venv\\Scripts\\python.exe" "-m" "pip" "install" "--disable-pip-version-check"'
        ' --target "C:\\cell\\lib" --quiet %*\n'
    )


def test_find_uv_falls_back_to_the_uv_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uv = tmp_path / "uv"
    uv.write_text("")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("UV", str(uv))
    assert process_backend._find_uv() == str(uv)


def test_find_uv_without_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("UV", raising=False)
    assert process_backend._find_uv() is None


def test_works_without_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no uv, the sandbox is a standard-library venv and installs use its pip."""
    monkeypatch.setattr(process_backend, "_find_uv", lambda: None)
    backend = ProcessIPythonBackend(sandbox_venv_path=str(tmp_path / "venv"), packages=[])
    result = backend.run_cell(
        "import shutil\n"
        "import subprocess\n"
        "subprocess.check_call([shutil.which('install-package'), 'six'])\n"
        "import six\n"
        "print('six', six.__version__)"
    )
    assert result["success"] is True, result
    assert "six" in result["stdout"]
    assert not (tmp_path / "venv" / "pyvenv.cfg").read_text().count("uv =")


def test_extra_packages_are_added_to_the_default_list() -> None:
    """extra_packages extends the defaults (no duplicates); packages still replaces them."""
    from code_execution.process_backend import _DEFAULT_SANDBOX_PACKAGES

    backend = ProcessIPythonBackend(extra_packages=["rpy2", "numpy"])
    assert backend._packages == [*_DEFAULT_SANDBOX_PACKAGES, "rpy2"]

    backend = ProcessIPythonBackend(packages=["ipython"], extra_packages=["rpy2"])
    assert backend._packages == ["ipython", "rpy2"]

    assert ProcessIPythonBackend()._packages == list(_DEFAULT_SANDBOX_PACKAGES)
