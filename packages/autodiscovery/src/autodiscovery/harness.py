"""Pluggable experiment harnesses.

AutoDS's own harness is the AG2 group chat (programmer, code executor, code analyst). An external
harness does the same job, implementing one experiment plan, with a coding agent instead:

- ``codex``: the OpenAI Codex CLI (``codex exec``), with an OpenAI model.
- ``claude_agent``: the Claude Agent SDK (``claude-agent-sdk``), with an Anthropic model.

Whatever the harness, AutoDS's reviewer, reviser, generator and belief scoring stay the same, so
runs differ only in how the experiment was done. The agent works in a folder holding links to the
datasets. It must leave a self-contained ``experiment.py`` and an ``analysis.md``; the harness then
runs ``experiment.py`` itself, headless, so the code output AutoDS reviews is reproducible and
comparable.

Each attempt, including each revision, is a fresh agent session: a revision gets the task, the
files left in the folder and the reviewer's feedback, not the whole history of earlier attempts,
so its cost does not grow with every round. Agents run with user-level configuration off and are
confined: Codex in its workspace-write sandbox, Claude in Claude Code's bash sandbox with file
edits limited to the work folder.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field

HARNESSES = ("native", "codex", "claude_agent")

# Plots must never open a window: on macOS the default backend blocks until it is closed.
HEADLESS_ENV = {"MPLBACKEND": "Agg"}

TASK_RULES = """\
You are implementing one data-analysis experiment. Work only in the current directory.

Deliverables (both required):
1. `experiment.py`: one self-contained Python script that loads the data, runs the analysis in the
   experiment plan and prints every result needed to judge the hypothesis. It must run with
   `{python} experiment.py` from this directory, with no arguments, in under {timeout} minutes.
2. `analysis.md`: a short analysis of what the printed results show for the hypothesis, including
   anything that went wrong or limits the conclusion.

Do what the plan asks; do not add analyses it does not ask for. Run `experiment.py` yourself and fix
it until it works and the output is what you intend. Use `{python}` for Python; the common
scientific packages are installed. Figures: call `matplotlib.use("Agg")` before importing pyplot and
save figures with `plt.savefig(...)`; never call `plt.show()` (this overrides any instruction to use
plt.show). The dataset files are in this directory: {datasets}.
{library}
"""

REVISION = """\

A previous attempt at this experiment is in this folder (`experiment.py`, `analysis.md` and anything
else it wrote). AutoDS's reviewer judged it as below. Revise the files to fix the blocking problems
(and the limitations where that is cheap), run `experiment.py` again, and finish when both files
are updated.

{feedback}
"""


@dataclass
class HarnessResult:
    """One harness attempt at an experiment."""

    code: str
    output: str
    analysis: str
    success: bool
    usage: dict = field(default_factory=dict)
    session: str | None = None


def _read(path: str) -> str:
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _clip(out: str, limit: int = 60_000) -> str:
    """Keep both ends of long output with an explicit notice (the head has setup, the tail the results)."""
    if len(out) <= limit:
        return out
    half = limit // 2
    return (
        out[:half]
        + f"\n\n... [output truncated: {len(out) - limit} of {len(out)} characters omitted from the "
        "middle] ...\n\n" + out[-half:]
    )


class ExternalHarness:
    """Shared work-folder setup, prompt and canonical re-run for agent harnesses."""

    name = "external"

    def __init__(
        self,
        model: str,
        work_root: str,
        dataset_paths: list[str],
        datalib_dirs: list[str] | None = None,
        python: str | None = None,
        timeout_min: int = 30,
        attempt_timeout_min: int = 45,
    ):
        self.model = model.split("/", 1)[-1]
        self.work_root = work_root
        self.dataset_paths = [os.path.abspath(p) for p in dataset_paths]
        self.datalib_dirs = [os.path.abspath(d) for d in (datalib_dirs or [])]
        self.python = python or os.environ.get("AD_HARNESS_PYTHON") or sys.executable
        self.timeout_min = timeout_min
        self.attempt_timeout_min = attempt_timeout_min
        self.session: str | None = None
        self.dir: str | None = None
        self.attempts = 0

    def start(self, node_id: str) -> None:
        """A fresh work folder for a new experiment node."""
        self.dir = os.path.join(self.work_root, node_id)
        os.makedirs(self.dir, exist_ok=True)
        for p in self.dataset_paths:
            link = os.path.join(self.dir, os.path.basename(p))
            if not os.path.exists(link):
                os.symlink(p, link)
        self.session = None
        self.attempts = 0

    def env(self) -> dict:
        """Environment for the agent and the re-run: headless plotting, matplotlib cache in the folder."""
        return {**os.environ, **HEADLESS_ENV, "MPLCONFIGDIR": os.path.join(self.dir, ".mplconfig")}

    def task(self, system_message: str, context: str) -> str:
        names = ", ".join(f"`{os.path.basename(p)}`" for p in self.dataset_paths)
        library = (
            (
                "Read-only reference material is in: "
                + ", ".join(f"`{d}`" for d in self.datalib_dirs)
            )
            if self.datalib_dirs
            else ""
        )
        rules = TASK_RULES.format(
            python=self.python, timeout=self.timeout_min, datasets=names, library=library
        )
        return f"{system_message}\n\n{rules}\n\n{context}"

    def rerun(self) -> tuple[str, bool]:
        script = os.path.join(self.dir, "experiment.py")
        if not os.path.exists(script):
            return "experiment.py was not written.", False
        try:
            p = subprocess.run(
                [self.python, "experiment.py"],
                cwd=self.dir,
                env=self.env(),
                capture_output=True,
                text=True,
                timeout=self.timeout_min * 60,
            )
            out = (
                p.stdout + ("\n[stderr]\n" + p.stderr[-4000:] if p.stderr.strip() else "")
            ).strip()
            return _clip(out), p.returncode == 0
        except subprocess.TimeoutExpired:
            return f"experiment.py did not finish in {self.timeout_min} minutes.", False

    def attempt(self, prompt: str) -> dict:  # implemented by subclasses; returns usage
        raise NotImplementedError

    def run(self, system_message: str, context: str, feedback: str | None = None) -> HarnessResult:
        """One attempt in a fresh session. For a revision, the prompt adds the reviewer's feedback."""
        prompt = self.task(system_message, context)
        if feedback is not None:
            prompt += REVISION.format(feedback=feedback)
        self.session = None
        self.attempts += 1
        usage = self.attempt(prompt)
        output, ok = self.rerun()
        analysis = _read(os.path.join(self.dir, "analysis.md")).strip()
        return HarnessResult(
            code=_read(os.path.join(self.dir, "experiment.py")),
            output=output,
            analysis=analysis or "No analysis.md was written.",
            success=ok and bool(analysis),
            usage=usage,
            session=self.session,
        )


class CodexHarness(ExternalHarness):
    """OpenAI Codex CLI, non-interactive (``codex exec --json``), in its workspace-write sandbox."""

    name = "codex"

    def attempt(self, prompt: str) -> dict:
        # A Codex home per attempt, outside the work folder: no user config, AGENTS.md or history.
        home = os.path.join(
            self.work_root, ".codex-home", f"{os.path.basename(self.dir)}-{self.attempts}"
        )
        os.makedirs(home, exist_ok=True)
        env = {
            **self.env(),
            "CODEX_HOME": home,
            "CODEX_API_KEY": os.environ.get("CODEX_API_KEY")
            or os.environ.get("OPENAI_API_KEY", ""),
        }
        cmd = [
            "codex", "exec", "--json", "--skip-git-repo-check", "-s", "workspace-write",
            "-m", self.model, "-C", self.dir, prompt,
        ]  # fmt: skip
        timed_out = False
        try:
            p = subprocess.run(
                cmd,
                env=env,
                cwd=self.dir,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=self.attempt_timeout_min * 60,
            )
            lines = p.stdout.splitlines()
        except subprocess.TimeoutExpired as e:
            timed_out = True
            out = e.stdout or ""
            lines = (out.decode(errors="replace") if isinstance(out, bytes) else out).splitlines()
        usage = {
            "harness": "codex", "model": self.model, "input_tokens": 0, "cached_input_tokens": 0,
            "output_tokens": 0, "turns": 0, "timed_out": timed_out,
        }  # fmt: skip
        for line in lines:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "thread.started":
                self.session = e.get("thread_id") or self.session
            elif e.get("type") == "turn.completed":
                u = e.get("usage") or {}
                usage["turns"] += 1
                for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    usage[k] += int(u.get(k) or 0)
        return usage


class ClaudeAgentHarness(ExternalHarness):
    """Claude Agent SDK (``claude-agent-sdk``), sandboxed to the work folder."""

    name = "claude_agent"
    TOOLS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep"]

    def attempt(self, prompt: str) -> dict:
        import anyio
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

        usage = {"harness": "claude_agent", "model": self.model, "timed_out": False}
        opts = ClaudeAgentOptions(
            model=self.model,
            cwd=self.dir,
            tools=self.TOOLS,  # the only tools the agent has
            # Pre-approved: reading and sandboxed shell. Write and Edit are deliberately not listed:
            # listing them would approve writes anywhere. acceptEdits approves them inside the work
            # folder only; anything else would need a person and is refused, since there is none.
            allowed_tools=["Bash", "Read", "Glob", "Grep"],
            permission_mode="acceptEdits",
            sandbox={
                "enabled": True,
                "autoAllowBashIfSandboxed": True,
                "allowUnsandboxedCommands": False,
            },
            setting_sources=[],
            env={**HEADLESS_ENV, "MPLCONFIGDIR": os.path.join(self.dir, ".mplconfig")},
            max_turns=80,
        )

        async def go():
            with anyio.move_on_after(self.attempt_timeout_min * 60) as scope:
                async for m in query(prompt=prompt, options=opts):
                    if isinstance(m, ResultMessage):
                        self.session = m.session_id
                        # A fresh session per attempt, so the SDK's running total is this attempt's cost.
                        usage.update(
                            {"cost_usd": m.total_cost_usd, "turns": m.num_turns, **(m.usage or {})}
                        )
            usage["timed_out"] = scope.cancelled_caught

        anyio.run(go)
        return usage


def make_harness(name: str, **kw) -> ExternalHarness:
    if name == "codex":
        return CodexHarness(**kw)
    if name == "claude_agent":
        return ClaudeAgentHarness(**kw)
    raise ValueError(f"unknown harness {name!r}; expected one of {HARNESSES}")
