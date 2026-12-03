"""Subprocess-based IPython execution backend for local isolated runs."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .ipython_session import ExecutionConfig

_DEFAULT_SANDBOX_PACKAGES = [
    "ipython",
    "numpy",
    "pandas",
    "matplotlib",
    "matplotlib-inline",
    "seaborn",
    "scikit-learn",
    "scipy",
    "statsmodels",
]

_SANDBOX_RUNNER = """\
import json
import sys
import traceback

from code_execution.ipython_session import ExecutionConfig, IPythonSession


def _format_error(exc: BaseException) -> dict[str, str]:
    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    }


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        allow_mime = payload.get("allow_mime")
        session = IPythonSession(
            use_subprocess=payload.get("use_subprocess", False),
            timeout_s=payload.get("timeout_s"),
            allow_mime=allow_mime,
            matplotlib_backend=payload.get(
                "matplotlib_backend",
                ExecutionConfig.matplotlib_backend,
            ),
        )
        result = session.run_cell(payload["code_str"])
    except BaseException as exc:
        result = {
            "stdout": "",
            "stderr": "",
            "rich_outputs": [],
            "success": False,
            "error": _format_error(exc),
        }
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
"""


_WINDOWS = os.name == "nt"

# Experiment code installs a package by running this command (a JSON list) with
# the package name appended. Cells read it from the environment rather than
# calling the install-package script, so no shell parses the package name:
# cmd.exe would treat the ">" in "scikit-learn>=1.3" as a redirection.
INSTALL_COMMAND_ENV = "CODE_EXECUTION_INSTALL_COMMAND"

# Records what a sandbox venv was built with, so a venv shared by several
# backends is built once.
_SANDBOX_MARKER = ".code-execution-sandbox.json"
_SANDBOX_LOCK = threading.Lock()


def _find_uv() -> str | None:
    """Return the path to ``uv`` if it is installed, else None.

    ``uv run`` and ``uv tool run`` set ``UV`` to the binary they were started
    from, which finds uv even when it is not on PATH.
    """
    uv = shutil.which("uv") or os.environ.get("UV")
    return uv if uv and os.path.exists(uv) else None


def _venv_bin(venv_path: Path) -> Path:
    """Return a venv's scripts directory: ``Scripts`` on Windows, ``bin`` elsewhere."""
    return venv_path / ("Scripts" if _WINDOWS else "bin")


def _venv_python(venv_path: Path) -> Path:
    """Return the path to a venv's Python interpreter."""
    return _venv_bin(venv_path) / ("python.exe" if _WINDOWS else "python")


def _pip_install(uv: str | None, python_bin: Path) -> list[str]:
    """Return the command that installs packages into the venv of ``python_bin``.

    uv when it is installed, because it is much faster; otherwise the venv's own
    pip, so the backend needs nothing beyond Python itself.
    """
    if uv:
        return [uv, "pip", "install", "--python", str(python_bin)]
    return [str(python_bin), "-m", "pip", "install", "--disable-pip-version-check"]


def _run(command: list[str]) -> None:
    """Run a setup command; on failure, raise with the command's own error output."""
    # errors="replace": the output is in whatever encoding the tool chose, and a
    # byte the locale codec rejects must not hide the real failure.
    proc = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        output = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(
            f"Setting up the process backend's sandbox failed: {' '.join(command)}\n{output}"
        )


_INSTALL_PACKAGE_CMD = (
    '@python -c "import json, os, subprocess, sys; '
    f"sys.exit(subprocess.call(json.loads(os.environ['{INSTALL_COMMAND_ENV}']) + sys.argv[1:]))\" %*\n"
)


def _write_install_script(script_dir: str, install: list[str], target: str) -> None:
    """Write the ``install-package`` command, which installs a package for one cell.

    It runs ``install`` (see :func:`_pip_install`) with ``--target``, so packages
    go into a per-cell directory. On Windows it is a batch file,
    ``install-package.cmd``, which runs the command in ``INSTALL_COMMAND_ENV``
    with the sandbox's ``python``, first on the cell's PATH. Taking the paths
    from the environment keeps the file ASCII: cmd.exe reads a batch file in the
    OEM code page, so a path under a profile directory with a
    non-ASCII name would not survive being written into it.
    """
    if _WINDOWS:
        with open(os.path.join(script_dir, "install-package.cmd"), "w", encoding="ascii") as f:
            f.write(_INSTALL_PACKAGE_CMD)
        return
    command = " ".join(f'"{part}"' for part in install)
    script_path = os.path.join(script_dir, "install-package")
    with open(script_path, "w") as f:
        f.write(f"""#!/bin/sh
# Install a Python package into the per-process temp directory.
exec {command} --target "{target}" --quiet "$@"
""")
    os.chmod(script_path, 0o755)


# TODO: Transplant this implementation onto asta_sandbox.SandboxBase (making run_cell
# async via asyncio.to_thread) and move it into the asta-sandbox library as a first-class
# local process backend alongside InProcessExecutor and ModalEphemeralExecutor. Once done,
# _IPythonBackendAdapter in agents.py can be removed and ProcessIPythonBackend can be used
# directly wherever a SandboxBase is expected.
class ProcessIPythonBackend:
    """Backend that executes IPython cells in isolated subprocesses.

    Each backend instance lazily creates a *base sandbox venv* with a curated
    set of packages (mirroring the Modal sandbox image).  Individual
    ``run_cell`` invocations get a per-process temporary directory so that any
    ``pip install`` executed by experiment code does **not** mutate the
    base venv.
    """

    def __init__(
        self,
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        packages: list[str] | None = None,
        sandbox_venv_path: str | None = None,
    ) -> None:
        """Initialize the backend with optional working directory and env vars."""
        self._cwd = cwd
        self._env = env
        self._packages = packages if packages is not None else list(_DEFAULT_SANDBOX_PACKAGES)
        self._sandbox_venv_path: Path | None = (
            Path(sandbox_venv_path) if sandbox_venv_path else None
        )
        self._sandbox_ready = False
        self._uv: str | None = None
        self._owned_venv_dir: tempfile.TemporaryDirectory[str] | None = None

    # -- lazy venv setup -----------------------------------------------------

    def _ensure_sandbox(self) -> Path:
        """Create the base sandbox venv if it doesn't already exist."""
        if self._sandbox_ready and self._sandbox_venv_path is not None:
            return self._sandbox_venv_path
        # One build at a time: backends on several threads may share a venv.
        with _SANDBOX_LOCK:
            return self._build_sandbox()

    def _build_sandbox(self) -> Path:
        uv = _find_uv()

        if self._sandbox_venv_path is None:
            self._owned_venv_dir = tempfile.TemporaryDirectory(prefix="process_sandbox_")
            self._sandbox_venv_path = Path(self._owned_venv_dir.name)

        venv_path = self._sandbox_venv_path
        python_bin = _venv_python(venv_path)

        # Install code_execution package so the sandbox runner can import it.
        code_exec_pkg = Path(__file__).resolve().parent.parent.parent
        if (code_exec_pkg / "pyproject.toml").is_file():
            # Running from local workspace
            install_spec = ["-e", str(code_exec_pkg)]
        else:
            # Running from pip-installed cli
            version = importlib.metadata.version("asta-code-execution")
            install_spec = [f"asta-code-execution=={version}"]

        # A venv another backend already built with the same contents is ready.
        marker = venv_path / _SANDBOX_MARKER
        built_with = json.dumps({"packages": self._packages, "code_execution": install_spec})
        if python_bin.exists() and marker.is_file() and marker.read_text() == built_with:
            self._uv = uv
            self._sandbox_ready = True
            return venv_path

        if not python_bin.exists():
            if uv:
                _run([uv, "venv", str(venv_path), "--seed", "--python", sys.executable])
            else:
                _run([sys.executable, "-m", "venv", str(venv_path)])

        install = _pip_install(uv, python_bin)

        # Install curated packages
        if self._packages:
            _run([*install, *self._packages])

        _run([*install, *install_spec])
        marker.write_text(built_with)

        self._uv = uv
        self._sandbox_ready = True
        return venv_path

    @property
    def sandbox_python(self) -> str:
        """Return the path to the sandbox venv's Python interpreter."""
        venv = self._ensure_sandbox()
        return str(_venv_python(venv))

    # -- cell execution ------------------------------------------------------

    def run_cell(
        self,
        code_str: str,
        *,
        use_subprocess: bool = False,
        timeout_s: float | None = None,
        allow_mime: Iterable[str] | None = None,
        matplotlib_backend: str | None = ExecutionConfig.matplotlib_backend,
    ) -> dict[str, Any]:
        """Execute a code cell in an isolated subprocess and return normalized outputs."""
        venv_path = self._ensure_sandbox()
        python_bin = str(_venv_python(venv_path))

        payload = {
            "code_str": code_str,
            "use_subprocess": use_subprocess,
            "timeout_s": None,
            "allow_mime": list(allow_mime) if allow_mime else None,
            "matplotlib_backend": matplotlib_backend,
        }

        child_env = os.environ.copy()
        if self._env:
            child_env.update(self._env)

        # Per-cell temp directory for any packages installed by experiment code.
        # An `install-package` script on PATH installs into this directory
        # with `pip install --target`, keeping the base sandbox venv clean.
        cell_tmp = tempfile.mkdtemp(prefix="cell_pkgs_")
        try:
            cell_install_dir = os.path.join(cell_tmp, "lib")
            os.makedirs(cell_install_dir, exist_ok=True)

            existing_pp = child_env.get("PYTHONPATH", "")
            child_env["PYTHONPATH"] = (
                f"{cell_install_dir}{os.pathsep}{existing_pp}" if existing_pp else cell_install_dir
            )

            # Create an install-package script that experiment code calls
            # to install packages into the per-process temp directory.
            script_dir = os.path.join(cell_tmp, "bin")
            os.makedirs(script_dir, exist_ok=True)
            install = _pip_install(self._uv, Path(python_bin))
            _write_install_script(script_dir, install, cell_install_dir)
            child_env[INSTALL_COMMAND_ENV] = json.dumps(
                [*install, "--target", cell_install_dir, "--quiet"]
            )

            child_env["PATH"] = os.pathsep.join(
                [script_dir, str(_venv_bin(venv_path)), child_env.get("PATH", "")]
            )
            child_env["VIRTUAL_ENV"] = str(venv_path)

            try:
                proc = subprocess.run(
                    [python_bin, "-c", _SANDBOX_RUNNER],
                    input=json.dumps(payload),
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=timeout_s,
                    cwd=self._cwd,
                    env=child_env,
                )
            except subprocess.TimeoutExpired:
                return {
                    "stdout": "",
                    "stderr": "",
                    "rich_outputs": [],
                    "success": False,
                    "error": {
                        "type": "TimeoutError",
                        "message": f"Process execution timed out after {timeout_s}s",
                        "traceback": "",
                    },
                }
        finally:
            shutil.rmtree(cell_tmp, ignore_errors=True)

        stdout = proc.stdout or ""
        stderr = proc.stderr or ""

        try:
            result = json.loads(stdout) if stdout.strip() else {}
        except json.JSONDecodeError:
            return {
                "stdout": "",
                "stderr": stderr,
                "rich_outputs": [],
                "success": False,
                "error": {
                    "type": "RuntimeError",
                    "message": "Subprocess output was not valid JSON.",
                    "traceback": stdout,
                },
            }

        if stderr:
            result.setdefault("stderr", "")
            result["stderr"] = f"{result['stderr']}{stderr}"
        return result
