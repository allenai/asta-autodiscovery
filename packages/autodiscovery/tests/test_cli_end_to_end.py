"""Run the auto-discovery CLI from start to finish against a stub model.

The CLI is started the way a user starts it, as a child process with its output
piped, and runs two experiments whose code really executes. Everything on the
way is exercised on the platform the tests run on: linking the dataset into the
working directory, the chdir each cell starts with, the backend's sandbox, the
`install-package` command, and writing model text the platform's default
encoding cannot hold. On Windows each of those failed in 2.0.0.

The model is a local HTTP server that answers every request with the smallest
valid reply, so no key is needed and no tokens are spent.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

# Characters real models emit that cp1252, Windows' default encoding for files
# and pipes, cannot encode (χ, ≥, →, ρ, ≈).
NON_CP1252 = "χ² ≥ 3.84 → ρ ≈ 0.9"

# The experiment code the stub "writes". It finds the dataset by a relative
# path, which only works if the cell starts in the working directory.
CELL = """\
import glob
import os
import pandas as pd
{install}
paths = sorted(p.replace(os.sep, "/") for p in glob.glob("**/*.csv", recursive=True))
print("datasets in the working directory:", paths, "μ ≥ 0")
df = pd.read_csv(paths[0])
print("dataset is a symlink:", os.path.islink(paths[0]))
print(df.describe())
"""

# Put on the CLI's PYTHONPATH as sitecustomize.py, this makes the CLI process
# unable to link files the way a locked-down machine is. A standard Windows user
# without Developer Mode may not create symlinks (WinError 1314), which is what
# stopped 2.0.0; CI runners are administrators and may, so the refusal has to be
# arranged. Where Windows allows it, the privilege is really removed from the
# process, and the refusal comes from the operating system. Otherwise os.symlink
# is replaced with one that fails the same way. The environment variable is
# "symlink", or "symlink,hardlink" to leave copying as the only way.
REFUSE_LINKS = """\
import os
import sys
import tempfile

_refuse = os.environ.get("AUTODISCOVERY_TEST_REFUSE_LINKS", "").split(",")


def _refused(*args, **kwargs):
    error = OSError(1, "A required privilege is not held by the client")
    error.winerror = 1314
    raise error


def _symlink_allowed():
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "a")
        open(src, "w").close()
        try:
            os.symlink(src, os.path.join(d, "b"))
        except OSError:
            return False
        return True


def _drop_symlink_privilege():
    import ctypes
    from ctypes import wintypes

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("Count", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.LookupPrivilegeValueW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(LUID),
    ]
    advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    token = wintypes.HANDLE()
    # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0020 | 0x0008, token):
        return
    privileges = TOKEN_PRIVILEGES(Count=1, Attributes=0x0004)  # SE_PRIVILEGE_REMOVED
    if advapi32.LookupPrivilegeValueW(
        None, "SeCreateSymbolicLinkPrivilege", ctypes.byref(privileges.Luid)
    ):
        advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(privileges), 0, None, None)
    kernel32.CloseHandle(token)


if "symlink" in _refuse:
    if os.name == "nt":
        try:
            _drop_symlink_privilege()
        except Exception as e:
            print(f"could not drop the symlink privilege: {e!r}", file=sys.stderr)
    if _symlink_allowed():
        os.symlink = _refused
        print("symlinks refused: by a replaced os.symlink", file=sys.stderr)
    else:
        print("symlinks refused: by the operating system", file=sys.stderr)
if "hardlink" in _refuse:
    os.link = _refused
"""

# A prompt with double quotes, which Windows PowerShell 5.1 drops from an
# argument, and so the reason text flags take @file.
INTENT = 'Focus on "dose-response" effects'


def _install_snippet(messages: list[dict]) -> str:
    """Return the install() helper the CLI tells the model to define, plus one call."""
    for message in messages:
        text = message.get("content") if isinstance(message.get("content"), str) else ""
        found = re.search(r"\n((?:import [^\n]+\n)+\ndef install\(package\):\n    [^\n]+\n)", text)
        if found:
            return found.group(1) + "install('six')\nimport six\nprint('six', six.__version__)\n"
    return ""


def _instance(schema: dict, defs: dict, name: str = "") -> object:
    """Return a minimal value that satisfies a JSON schema."""
    if "$ref" in schema:
        key = schema["$ref"].split("/")[-1]
        return _instance(defs[key], defs, key)
    for combo in ("anyOf", "oneOf"):
        if combo in schema:
            options = [s for s in schema[combo] if s.get("type") != "null"] or schema[combo]
            return _instance(options[0], defs, name)
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {k: _instance(v, defs, k) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return [_instance(schema.get("items", {}), defs, name)]
    if kind == "boolean":
        return True
    if kind == "integer":
        return 1
    if kind == "number":
        return 0.5
    return f"stub {name} ({NON_CP1252})".strip()


def _answer(body: dict) -> str:
    response_format = body.get("response_format") or {}
    if response_format.get("type") != "json_schema":
        return f"Stub analysis: the figure shows {NON_CP1252}."
    json_schema = response_format["json_schema"]
    schema = json_schema.get("schema", {})
    if json_schema.get("name") == "ExperimentCode" or set(schema.get("properties", {})) == {"code"}:
        return json.dumps({"code": CELL.format(install=_install_snippet(body.get("messages", [])))})
    return json.dumps(_instance(schema, schema.get("$defs", {})))


class _StubModel(BaseHTTPRequestHandler):
    """An OpenAI-compatible chat endpoint."""

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        message = {"role": "assistant", "content": _answer(body)}
        reply = {
            "id": "stub",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body.get("model", "stub"),
            "choices": [
                {"index": i, "message": message, "finish_reason": "stop"}
                for i in range(int(body.get("n") or 1))
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def stub_model() -> Iterator[str]:
    """Serve the stub model and yield its base URL."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


ROWS = [f"{x / 6:.2f},{3 + 0.8 * x / 6 + (x % 5) / 10:.2f},{'AB'[x % 2]}" for x in range(60)]
PLANTS = "fertilizer,height,site\n" + "\n".join(ROWS) + "\n"


# Two experiments, one at a time. Without these the CLI's defaults apply: two
# worker threads, each with a working directory of its own.
SERIAL = ["--n_experiments", "2", "--n_threads", "1", "--batch_size", "1"]


def _run_cli(
    tmp_path: Path, stub_model: str, arguments: list[str], refuse_links: str = ""
) -> tuple[int, str, Path]:
    """Run the CLI; return its exit code, its output and its out_dir."""
    out_dir = tmp_path / "out"
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()

    env = dict(os.environ)
    # Leave the child's output encoding at the platform default: a pipe on
    # Windows is cp1252, which is what a user redirecting to a file gets.
    for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(name, None)
    env.update(
        OPENAI_API_KEY="stub",
        OPENAI_API_BASE=stub_model,
        TMPDIR=str(temp_dir),
        TEMP=str(temp_dir),
        TMP=str(temp_dir),
    )
    if refuse_links:
        site_dir = tmp_path / "site"
        site_dir.mkdir()
        (site_dir / "sitecustomize.py").write_text(REFUSE_LINKS, encoding="utf-8")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(site_dir), env.get("PYTHONPATH")]))
        env["AUTODISCOVERY_TEST_REFUSE_LINKS"] = refuse_links

    command = [
        sys.executable,
        "-m",
        "autodiscovery.easy",
        *("--model", "openai/stub"),
        *("--k_experiments", "2"),
        *("--n_belief_samples", "2"),
        *("--name", "Plants"),
        *("--out_dir", str(out_dir)),
        *arguments,
    ]
    proc = subprocess.run(
        command,
        env=env,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=1500,
    )
    log = proc.stdout.decode("utf-8", errors="replace")

    assert "UnicodeEncodeError" not in log
    if refuse_links:
        assert "symlinks refused: by" in log
    # The working directory, which holds links to the data or copies of it, is
    # gone however the run ended.
    assert not list(temp_dir.glob("autodiscovery_work_*"))
    return proc.returncode, log, out_dir


@pytest.mark.parametrize(
    ("backend", "refuse_links"),
    [
        ("local", ""),
        ("process", ""),
        # No symlinks, as for a standard Windows user: the data is hard-linked.
        ("local", "symlink"),
        ("process", "symlink"),
        # No links at all, as across volumes without symlink rights: the data is copied.
        ("local", "symlink,hardlink"),
    ],
)
def test_cli_runs_experiments_end_to_end(
    tmp_path: Path, stub_model: str, backend: str, refuse_links: str
) -> None:
    data = tmp_path / "data" / "plants.csv"
    data.parent.mkdir()
    data.write_text(PLANTS, encoding="ascii")
    # With a byte-order mark, as Windows editors and PowerShell 5.1 write UTF-8.
    intent = tmp_path / "intent.md"
    intent.write_text(INTENT, encoding="utf-8-sig")

    exit_code, log, out_dir = _run_cli(
        tmp_path,
        stub_model,
        [*SERIAL, "--backend", backend, "--intent", f"@{intent}", str(data)],
        refuse_links,
    )

    assert exit_code == 0, log[-4000:]
    # The startup check's cell is not logged; each experiment's code is.
    assert log.count("Success: True") >= 2, log[-4000:]
    assert "datasets in the working directory: ['plants.csv']" in log
    # The cell read the data through whichever link the machine allowed.
    assert f"dataset is a symlink: {not refuse_links}" in log, log[-4000:]
    assert ("it was copied there instead" in log) == ("hardlink" in refuse_links)
    if backend == "process":
        # The cell installed a package with the install-package command and imported it.
        assert re.search(r"six 1\.", log), log[-4000:]

    assert json.loads((out_dir / "args.json").read_text(encoding="utf-8"))["user_query"] == INTENT
    results = (out_dir / "mcts_nodes.csv").read_text(encoding="utf-8")
    assert "χ²" in results
    # The report can be rebuilt later: the metadata outlives the working directory.
    assert json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))["name"] == "Plants"


@pytest.mark.parametrize(
    ("backend", "refuse_links"), [("local", ""), ("process", ""), ("process", "symlink")]
)
def test_cli_runs_with_its_default_threads(
    tmp_path: Path, stub_model: str, backend: str, refuse_links: str
) -> None:
    """With the defaults, cells run on two threads, each in a directory of its own.

    The data has to be in each of them. In 2.0.0 it was only in the directory
    the first cell ran in, so every later cell failed to find it.
    """
    data = tmp_path / "data" / "plants.csv"
    data.parent.mkdir()
    data.write_text(PLANTS, encoding="ascii")

    exit_code, log, out_dir = _run_cli(
        tmp_path,
        stub_model,
        ["--n_experiments", "5", "--backend", backend, str(data)],
        refuse_links,
    )

    assert exit_code == 0, log[-4000:]
    assert "datasets in the working directory: []" not in log, log[-4000:]
    assert log.count("datasets in the working directory: ['plants.csv']") >= 5, log[-4000:]
    assert "Success: False" not in log, log[-4000:]
    assert (out_dir / "mcts_nodes.csv").exists()


@pytest.mark.parametrize("refuse_links", ["", "symlink"])
def test_cli_takes_a_directory_and_awkward_file_names(
    tmp_path: Path, stub_model: str, refuse_links: str
) -> None:
    """A dataset directory, and a file whose path has spaces and non-ASCII letters.

    A directory is linked whole, so its files are below the working directory's
    top level; without symlink rights it can only be copied.
    """
    folder = tmp_path / "field trial"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.csv").write_text(PLANTS, encoding="ascii")
    (folder / "sub" / "b.csv").write_text(PLANTS, encoding="ascii")
    awkward = tmp_path / "données ünï" / "étude plants.csv"
    awkward.parent.mkdir()
    awkward.write_text("dose µg,höhe,site\n" + "\n".join(ROWS) + "\n", encoding="utf-8")

    exit_code, log, out_dir = _run_cli(
        tmp_path,
        stub_model,
        [*SERIAL, "--backend", "local", "--description", "Essai “au champ”"]
        + [str(folder), str(awkward)],
        refuse_links,
    )

    assert exit_code == 0, log[-4000:]
    assert log.count("Success: True") >= 2, log[-4000:]
    assert "'field trial/a.csv', 'field trial/sub/b.csv'" in log
    # Without symlinks the directory is rebuilt from hard links, not copied.
    assert "it was copied there instead" not in log
    assert (out_dir / "mcts_nodes.csv").exists()


def test_cli_stops_at_startup_when_a_dataset_is_missing(tmp_path: Path, stub_model: str) -> None:
    exit_code, log, _ = _run_cli(tmp_path, stub_model, [*SERIAL, str(tmp_path / "nope.csv")])

    assert exit_code == 2
    assert "Dataset path not found" in log
