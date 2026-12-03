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
import pandas as pd
{install}
paths = sorted(glob.glob("*.csv"))
print("datasets in the working directory:", paths, "μ ≥ 0")
df = pd.read_csv(paths[0])
print(df.describe())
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


@pytest.mark.parametrize("backend", ["local", "process"])
def test_cli_runs_experiments_end_to_end(tmp_path: Path, stub_model: str, backend: str) -> None:
    data = tmp_path / "data" / "plants.csv"
    data.parent.mkdir()
    rows = [f"{x / 6:.2f},{3 + 0.8 * x / 6 + (x % 5) / 10:.2f},{'AB'[x % 2]}" for x in range(60)]
    data.write_text("fertilizer,height,site\n" + "\n".join(rows) + "\n", encoding="ascii")
    # With a byte-order mark, as Windows editors and PowerShell 5.1 write UTF-8.
    intent = tmp_path / "intent.md"
    intent.write_text(INTENT, encoding="utf-8-sig")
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

    command = [
        sys.executable,
        "-m",
        "autodiscovery.easy",
        *("--model", "openai/stub"),
        *("--backend", backend),
        *("--n_experiments", "2"),
        *("--k_experiments", "2"),
        *("--n_threads", "1"),
        *("--batch_size", "1"),
        *("--n_belief_samples", "2"),
        *("--name", "Plants"),
        *("--intent", f"@{intent}"),
        *("--out_dir", str(out_dir)),
        str(data),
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

    assert proc.returncode == 0, log[-4000:]
    assert "UnicodeEncodeError" not in log
    # The startup check's cell is not logged; each experiment's code is.
    assert log.count("Success: True") >= 2, log[-4000:]
    assert "datasets in the working directory: ['plants.csv']" in log
    if backend == "process":
        # The cell installed a package with the install-package command and imported it.
        assert re.search(r"six 1\.", log), log[-4000:]

    assert json.loads((out_dir / "args.json").read_text(encoding="utf-8"))["user_query"] == INTENT
    results = (out_dir / "mcts_nodes.csv").read_text(encoding="utf-8")
    assert "χ²" in results

    # The working directory, which holds links to the data or copies of it, is gone.
    assert not list(temp_dir.glob("autodiscovery_work_*"))
