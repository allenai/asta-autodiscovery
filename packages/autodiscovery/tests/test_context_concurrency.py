"""Several commands at once on one dataset: one builds, the others wait and use it; a build that did not finish is
reported by those that waited for it, not built again behind their backs; a run writes nothing into the dataset.
Each command is a process of its own (forked, so the stand-in model of test_context.py comes with it)."""

import hashlib
import multiprocessing
import os
import subprocess
import sys
import time

import pytest
import test_context as tc
from autodiscovery import run as engine
from autodiscovery.context import FAILED, LOCK
from autodiscovery.context.team import Team
from test_context import FIRST_CALLS, MODEL, cli, given, model, stub

inputs, offline = tc.inputs, tc.offline  # test_context's fixtures, here too

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="flock(2) and fork")
FORK = multiprocessing.get_context("fork")


def _command(inputs, log, n, extra, results, slow=0.0, die_at=None, gate=None):
    """One auto-discovery command, in this (forked) process: each model call is a line of `log`; the run is
    the stand-in for the engine, a line of `log` too. Puts (n, exit code, output) on `results`."""
    calls = {"n": 0}

    def call(self, name, reply, prompt):
        while gate and not os.path.exists(gate):  # hold the lock until the test lets go
            time.sleep(0.01)
        calls["n"] += 1
        if die_at and calls["n"] == die_at:
            os._exit(9)  # a crash: no message, no cleanup; the lock goes with the process
        with open(log, "a") as f:
            f.write(f"call {os.getpid()}\n")
        time.sleep(slow)
        return stub(model)(self, name, reply, prompt)

    Team.call = call

    def run_and_report(args):
        with open(log, "a") as f:
            f.write(f"run {os.getpid()}\n")

    engine.run_and_report = run_and_report
    got = cli(*given(inputs), "--model", MODEL, "--context_max_usd", "20", *extra)
    results.put((n, got.exit_code, got.output))


def _start(inputs, log, n, extra, results, **kw):
    p = FORK.Process(target=_command, args=(inputs, log, n, extra, results), kwargs=kw)
    p.start()
    return p


def _run_args(inputs, n):
    return [
        "--out_dir",
        os.path.join(inputs["run"] + f"-{n}"),
        "--intent",
        "Q",
        "--n_experiments",
        "1",
    ]


def _lines(log, kind):
    with open(log) as f:
        return [line for line in f if line.startswith(kind)]


def test_several_commands_at_once_build_the_dataset_once_and_all_run_on_it(inputs, tmp_path):
    log, results = str(tmp_path / "log"), FORK.Queue()
    procs = [_start(inputs, log, n, _run_args(inputs, n), results, slow=0.02) for n in range(4)]
    for p in procs:
        p.join(60)
    got = sorted(results.get(timeout=5) for _ in procs)
    assert [code for _, code, _ in got] == [0] * 4, got
    assert len(_lines(log, "call")) == FIRST_CALLS  # one build
    assert len({line.split()[1] for line in _lines(log, "call")}) == 1  # by one process
    assert len(_lines(log, "run")) == 4  # and every command ran on it
    reused = [out for _, _, out in got if "used as it is" in out]
    assert len(reused) == 3 and sum("waiting for it" in out for _, _, out in got) >= 1


def _two(inputs, tmp_path, first_extra, **kw):
    """A first command that builds, held at its first model call until a second command is waiting for the
    lock; then let go. Returns the log and {n: (exit code, output)} of those that reported."""
    log, results, gate = str(tmp_path / "log"), FORK.Queue(), str(tmp_path / "go")
    first = _start(inputs, log, 0, first_extra, results, gate=gate, **kw)
    while not os.path.exists(os.path.join(inputs["out"], ".context", "inputs.json")):
        time.sleep(0.01)
    second = _start(inputs, log, 1, ["--context_only"], results)
    time.sleep(1.0)  # the second is waiting on the lock by now
    open(gate, "w").close()
    first.join(30)
    second.join(30)
    got = {}
    while not results.empty():
        n, code, out = results.get(timeout=5)
        got[n] = (code, out)
    return log, first.exitcode, got


def test_a_crashed_build_is_reported_by_the_command_that_waited_and_resumed_by_the_next(
    inputs, tmp_path
):
    log, first, got = _two(inputs, tmp_path, ["--context_only"], die_at=3)
    assert first == 9 and 0 not in got  # crashed, holding the lock
    code, out = got[1]
    assert code == 1, out
    assert "waiting for it" in out
    assert "this command waited for did not finish: its process ended without saying why" in out
    builders = {line.split()[1] for line in _lines(log, "call")}
    assert len(builders) == 1  # the waiting command built nothing
    # the lock went with the crashed process; the next command resumes from the kept replies
    again = cli(*given(inputs), "--model", MODEL, "--context_only", "--context_max_usd", "20")
    assert again.exit_code == 0 and "replayed from kept replies" in again.output, again.output


def test_a_build_stopped_at_the_cap_is_reported_with_its_reason_by_the_command_that_waited(
    inputs, tmp_path
):
    cap = [
        "--context_only",
        "--context_max_usd",
        "0.3",
    ]  # the picks and one more call, then the cap
    _, first, got = _two(inputs, tmp_path, cap)
    assert got[0][0] == 4, got[0][1]
    code, out = got[1]
    assert code == 4 and "stopped at the spend cap" in out and "did not finish" in out, out
    assert os.path.exists(os.path.join(inputs["out"], ".context", FAILED))
    assert not os.path.exists(os.path.join(inputs["out"], ".context", "build.json"))


def _snapshot(root):
    out = {}
    for r, ds, fs in os.walk(root):
        for f in fs:
            path = os.path.join(r, f)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, root)] = (
                    hashlib.sha256(fh.read()).hexdigest(),
                    os.stat(path).st_mtime_ns,
                )
        out.update({os.path.relpath(os.path.join(r, d), root): "dir" for d in ds})
    return out


def test_a_run_writes_nothing_into_the_dataset(inputs, monkeypatch):
    """Not even a __pycache__ from the code that came with the data: the run imports its copy."""
    assert tc.run(inputs).exit_code == 0
    before = _snapshot(inputs["out"])
    assert os.path.join(".context", LOCK) in before

    def run_and_report(args):
        scripts = os.path.join(args.datalib_dir[1], "kano_project", "scripts")
        subprocess.run(  # without -B: Python writes __pycache__ beside the helper it imports
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {scripts!r}); import loader"],
            cwd=args.work_dir,
            check=True,
        )
        assert os.path.isdir(os.path.join(scripts, "__pycache__"))

    monkeypatch.setattr(engine, "run_and_report", run_and_report)
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    for n in range(2):
        result = cli(*("--datalib_dir", inputs["out"], *_run_args(inputs, n)), "--model", MODEL)
        assert result.exit_code == 0, result.output
    assert _snapshot(inputs["out"]) == before
