"""Text the engine writes or reads must name its encoding.

Without one, Python uses the platform default, which on Windows is cp1252: it
cannot encode the symbols model text is full of (χ², ≥, →), so writing the
results CSV failed at the end of every such run, after the tokens were spent.
Python's warn_default_encoding mode flags every open() that leaves it out, on
any platform, so these tests catch a regression without Windows.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path


def _run_strict(code: str, module: str) -> None:
    subprocess.run(
        [
            sys.executable,
            "-X",
            "warn_default_encoding",
            "-W",
            f"error::EncodingWarning:{module}",
            "-c",
            textwrap.dedent(code),
        ],
        check=True,
    )


def test_results_csv_is_utf8(tmp_path: Path) -> None:
    out = tmp_path / "nodes.csv"
    _run_strict(
        f"""
        from autodiscovery.nodes_to_csv import nodes_to_csv
        node = {{
            "id": "node_2_0",
            "level": 2,
            "node_idx": 0,
            "hypothesis": "χ² ≥ 3.84 → association",
            "experiment_plan": {{"objective": "ρ ≈ 0.9"}},
        }}
        nodes_to_csv([node], {str(out)!r})
        """,
        "autodiscovery.nodes_to_csv",
    )
    assert "χ² ≥ 3.84 → association" in out.read_text(encoding="utf-8")


def test_dataset_headers_are_read_as_utf8(tmp_path: Path) -> None:
    dataset = tmp_path / "d.csv"
    dataset.write_text("province,état\nÉquateur,1\n", encoding="utf-8")
    _run_strict(
        f"""
        from pathlib import Path
        from autodiscovery.easy import _sniff_columns
        assert [c["name"] for c in _sniff_columns(Path({str(dataset)!r}))] == ["province", "état"]
        """,
        "autodiscovery.easy",
    )


def test_printing_survives_a_console_that_cannot_encode_the_text() -> None:
    """Redirected output on Windows is cp1252; a strict ASCII stream stands in for it here."""
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "from autodiscovery.easy import cli_main\n"
            "try:\n    cli_main(['--help'])\nexcept SystemExit:\n    pass\n"
            "print('\\u03c7\\u00b2 \\u2265 3.84')\n",
        ],
        env={**os.environ, "PYTHONIOENCODING": "ascii:strict", "PYTHONUTF8": "0"},
        capture_output=True,
    )
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert b"\\u03c7" in done.stdout
