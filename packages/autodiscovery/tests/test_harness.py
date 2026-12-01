"""External harness loop: AutoDS reviews, revises and generates around the harness's work."""

import contextlib
import json

import pytest
from autodiscovery.args import ArgParser
from autodiscovery.harness import HarnessResult, make_harness
from autodiscovery.run import run_node_with_harness


class _Agent:
    def __init__(self, replies, system_message=""):
        self.replies = list(replies)
        self.system_message = system_message
        self.seen = []

    def generate_reply(self, messages):
        self.seen.append(list(messages))
        return self.replies.pop(0)


class _Harness:
    def __init__(self):
        self.calls = []

    def run(self, system, context, feedback=None):
        self.calls.append((system, context, feedback))
        n = len(self.calls)
        return HarnessResult(
            code=f"print({n})",
            output=str(n),
            analysis=f"analysis {n}",
            success=True,
            usage={"input_tokens": 10 * n, "cost_usd": 0.4},
            session="s1",
        )


class _Node:
    id = "node_2_0"


def _agents(reviews, revised='{"hypothesis": "h2", "experiment_plan": {}}'):
    return {
        "experiment_programmer": _Agent([], system_message="PROGRAMMER RULES"),
        "experiment_reviewer": _Agent([json.dumps(r) for r in reviews]),
        "experiment_reviser": _Agent([revised] * 5),
        "experiment_generator": _Agent(['{"experiments": []}']),
    }


QUERY = [
    {"name": "user_proxy", "role": "user", "content": "Hypothesis: h\n\nExperiment objective: o"}
]


def test_passes_first_time(tmp_path):
    agents, h = (
        _agents([{"blocking": [], "limitations": ["x"], "feedback": "ok", "success": True}]),
        _Harness(),
    )
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=2.0, usage_log=str(tmp_path / "u.jsonl")
    )
    names = [m["name"] for m in msgs]
    assert names == [
        "user_proxy",
        "experiment_programmer",
        "code_executor",
        "experiment_code_analyst",
        "experiment_reviewer",
        "experiment_generator",
    ]
    assert h.calls == [("PROGRAMMER RULES", QUERY[0]["content"], None)]
    assert json.loads(msgs[1]["content"])["code"] == "print(1)"
    assert len((tmp_path / "u.jsonl").read_text().splitlines()) == 1


def test_blocking_review_revises_in_the_same_session(tmp_path):
    reviews = [
        {"blocking": ["wrong weight"], "limitations": [], "feedback": "redo", "success": False},
        {"blocking": [], "limitations": [], "feedback": "fixed", "success": True},
    ]
    agents, h = _agents(reviews), _Harness()
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=2.0, usage_log=str(tmp_path / "u.jsonl")
    )
    assert len(h.calls) == 2 and "wrong weight" in h.calls[1][2]
    assert [m["name"] for m in msgs].count("experiment_reviser") == 1
    assert msgs[-1]["name"] == "experiment_generator"


def test_the_spend_cap_ends_revisions(tmp_path):
    """Each attempt costs $0.40: revised at $0.40 and $0.80, stopped at $1.20, over the $1 cap."""
    blocked = {"blocking": ["still wrong"], "limitations": [], "feedback": "no", "success": False}
    agents, h = _agents([blocked] * 5), _Harness()
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=1.0, usage_log=str(tmp_path / "u.jsonl")
    )
    assert len(h.calls) == 3 and msgs[-1]["name"] == "experiment_generator"


def test_the_count_ends_revisions_before_the_spend_cap(tmp_path):
    """$0.40 an attempt under a $100 cap: two revisions allowed, so three attempts."""
    blocked = {"blocking": ["still wrong"], "limitations": [], "feedback": "no", "success": False}
    agents, h = _agents([blocked] * 5), _Harness()
    msgs = run_node_with_harness(
        h,
        agents,
        QUERY,
        _Node(),
        max_usd=100.0,
        max_revisions=2,
        usage_log=str(tmp_path / "u.jsonl"),
    )
    assert len(h.calls) == 3 and msgs[-1]["name"] == "experiment_generator"
    assert [m["name"] for m in msgs].count("experiment_reviser") == 2


def test_an_unknown_price_still_allows_revisions_up_to_the_count(tmp_path, monkeypatch):
    """The harness reports no cost and the agents none: the count alone bounds the revisions."""
    blocked = {"blocking": ["still wrong"], "limitations": [], "feedback": "no", "success": False}
    agents, h = _agents([blocked] * 5), _Harness()
    real = h.run

    def free(*a, **k):
        res = real(*a, **k)
        res.usage = {"input_tokens": 10}
        return res

    monkeypatch.setattr(h, "run", free)
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=2.0, max_revisions=3, usage_log=str(tmp_path / "u.jsonl")
    )
    assert len(h.calls) == 4 and [m["name"] for m in msgs].count("experiment_reviser") == 3


def test_an_unfixable_limitation_does_not_block(tmp_path):
    """The reviewer records what the data cannot establish as a limitation: no revision follows."""
    review = {
        "blocking": [],
        "limitations": [
            "the data have no measure of bed-net use, so the effect cannot be separated"
        ],
        "feedback": "inconclusive on this point",
        "success": False,
    }
    agents, h = _agents([review]), _Harness()
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=2.0, usage_log=str(tmp_path / "u.jsonl")
    )
    assert len(h.calls) == 1 and "experiment_reviser" not in [m["name"] for m in msgs]


def test_a_fixable_problem_still_blocks(tmp_path):
    reviews = [
        {
            "blocking": ["age coded in months, read as years"],
            "limitations": [],
            "feedback": "redo",
            "success": True,
        },
        {"blocking": [], "limitations": [], "feedback": "fixed", "success": True},
    ]
    agents, h = _agents(reviews), _Harness()
    msgs = run_node_with_harness(
        h, agents, QUERY, _Node(), max_usd=2.0, usage_log=str(tmp_path / "u.jsonl")
    )
    assert len(h.calls) == 2 and [m["name"] for m in msgs].count("experiment_reviser") == 1


def test_harness_options_parse_and_default_to_native():
    from test_agent_prompts import _REQUIRED as req

    assert ArgParser().parse_args(req).harness == "native"
    a = ArgParser().parse_args(req + ["--harness", "codex", "--harness_model", "openai/gpt-6-sol"])
    assert (a.harness, a.harness_model) == ("codex", "openai/gpt-6-sol")


def test_external_harness_links_the_data(tmp_path):
    data = tmp_path / "d.csv"
    data.write_text("a\n1\n")
    h = make_harness(
        "codex", model="openai/gpt-6-sol", work_root=str(tmp_path / "h"), dataset_paths=[str(data)]
    )
    h.start("node_2_0")
    assert (tmp_path / "h" / "node_2_0" / "d.csv").read_text() == "a\n1\n"
    assert h.model == "gpt-6-sol"
    with pytest.raises(ValueError):
        make_harness("native", model="m", work_root=str(tmp_path), dataset_paths=[])


class _Recording(make_harness.__globals__["ExternalHarness"]):
    """An external harness whose 'agent' just records prompts and writes the files."""

    def __init__(self, *a, script="print('ok')", **kw):
        super().__init__(*a, **kw)
        self.prompts, self.script = [], script

    def attempt(self, prompt):
        self.prompts.append(prompt)
        with open(f"{self.dir}/experiment.py", "w") as f:
            f.write(self.script)
        with open(f"{self.dir}/analysis.md", "w") as f:
            f.write("done")
        return {"harness": "test"}


def test_rerun_is_headless_so_plt_show_cannot_hang(tmp_path):
    script = "import matplotlib.pyplot as plt\nplt.plot([1, 2])\nplt.show()\nprint('after show')\n"
    h = _Recording("m", str(tmp_path), [], script=script, timeout_min=1)
    h.start("n")
    r = h.run("SYS", "CTX")
    assert r.success and "after show" in r.output


def test_each_attempt_is_a_fresh_session_with_the_feedback(tmp_path):
    h = _Recording("m", str(tmp_path), [])
    h.start("n")
    h.session = "old"
    h.run("SYS", "CTX")
    h.run("SYS", "CTX", feedback="REVIEW: fix the weights")
    first, second = h.prompts
    assert "SYS" in first and "CTX" in first and "REVIEW" not in first
    assert "SYS" in second and "REVIEW: fix the weights" in second and "previous attempt" in second
    assert "never call `plt.show()`" in first


def test_anthropic_requests_mark_the_prompt_for_caching(monkeypatch):
    from autodiscovery import agents

    seen = {}
    monkeypatch.setattr(
        agents.llm, "complete", lambda model, messages, **kw: seen.update(kw) or object()
    )
    monkeypatch.setattr(
        agents.LiteLLMAG2Client, "get_usage", staticmethod(lambda r: {}), raising=False
    )
    for model, cached in (("anthropic/claude-sonnet-5-5", True), ("openai/gpt-6-sol", False)):
        seen.clear()
        client = agents.LiteLLMAG2Client({"model": model})
        # Usage recording on the fake response may fail; the request kwargs are what matter.
        with contextlib.suppress(Exception):
            client.create({"messages": [{"role": "user", "content": "hi"}]})
        assert ("cache_control_injection_points" in seen) is cached
