"""One experiment through the CLI against a real model. Nothing here is a stub.

Runs only when AUTODISCOVERY_LIVE_MODEL names a model and that provider's
credentials are in the environment, as in the "CLI, real model" CI job:

    AUTODISCOVERY_LIVE_MODEL=openai/gpt-6-luna pytest integration_tests/test_cli_real_model.py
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


@pytest.mark.skipif(not MODEL, reason="AUTODISCOVERY_LIVE_MODEL is not set")
@pytest.mark.parametrize("backend", ["process", "local"])
def test_one_experiment_with_a_real_model(tmp_path: Path, backend: str) -> None:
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
        *("--n_experiments", "1", "--n_threads", "1", "--batch_size", "1"),
        *("--name", "Plants"),
        *("--description", "Plant height in a field trial, by fertilizer dose and sunlight."),
        *("--intent", "Explore what drives plant height."),
        *("--out_dir", str(out_dir)),
        str(data),
    ]
    proc = subprocess.run(
        command, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=2400
    )
    log = proc.stdout.decode("utf-8", errors="replace")

    assert proc.returncode == 0, log[-6000:]
    # A run whose experiments all fail still exits 0, so look at the result itself.
    with open(out_dir / "mcts_nodes.csv", encoding="utf-8", newline="") as f:
        experiments = list(csv.DictReader(f))
    assert [e["success"] for e in experiments] == ["True"], log[-6000:]
    assert experiments[0]["analysis"].strip()
    assert (out_dir / "report" / "index.html").exists()
