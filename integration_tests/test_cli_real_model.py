"""Experiments through the CLI against a real model. Nothing here is a stub.

Skipped unless AUTODISCOVERY_LIVE_MODEL names a model; see README.md in this directory.
"""

from __future__ import annotations

import csv
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

MODEL = os.environ.get("AUTODISCOVERY_LIVE_MODEL", "")
# How many experiments each run does; more than one also uses the CLI's two worker threads.
EXPERIMENTS = int(os.environ.get("AUTODISCOVERY_LIVE_EXPERIMENTS", "1"))


@pytest.mark.skipif(not MODEL, reason="AUTODISCOVERY_LIVE_MODEL is not set")
@pytest.mark.parametrize("backend", ["process", "local"])
def test_experiments_with_a_real_model(tmp_path: Path, backend: str) -> None:
    rng = random.Random(0)
    rows = ["fertilizer_dose,sunlight_hours,height_cm"]
    for _ in range(200):
        dose, sun = rng.uniform(0, 10), rng.uniform(4, 12)
        rows.append(f"{dose:.2f},{sun:.1f},{20 + 3 * dose + 1.5 * sun + rng.gauss(0, 4):.1f}")
    data = tmp_path / "plants.csv"
    data.write_text("\n".join(rows) + "\n", encoding="ascii")
    out_dir = tmp_path / "out"

    command = [
        sys.executable,
        "-m",
        "autodiscovery.easy",
        *("--model", MODEL, "--belief_model", MODEL, "--vision_model", MODEL),
        *("--backend", backend),
        *("--n_experiments", str(EXPERIMENTS)),
        *("--name", "Plants"),
        *("--description", "Plant height in a field trial, by fertilizer dose and sunlight."),
        *("--intent", "Explore what drives plant height."),
        *("--out_dir", str(out_dir)),
        str(data),
    ]
    # Echo the CLI's output as it arrives, so `pytest -s` shows the run's progress.
    lines = []
    with subprocess.Popen(
        command,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            sys.stdout.write(line)
            sys.stdout.flush()
    log = "".join(lines)

    assert proc.returncode == 0, log[-6000:]
    # A run whose experiments all fail still exits 0, so look at the result itself:
    # the model's code ran, and one experiment was recorded with its analysis.
    # Whether the reviewer agent then passed the experiment is the model's
    # judgement of its own work, not something this test can hold it to.
    assert "[CodeExecutor] Success: True" in log, log[-6000:]
    with open(out_dir / "mcts_nodes.csv", encoding="utf-8", newline="") as f:
        experiments = list(csv.DictReader(f))
    assert len(experiments) == EXPERIMENTS, log[-6000:]
    assert all(e["analysis"].strip() for e in experiments), log[-6000:]
    assert (out_dir / "report" / "index.html").exists()
