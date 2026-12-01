"""Prompt caching: where the dataset's context sits in each agent's prompt, and what the cache saved.

No test calls a model: litellm's completion is replaced by a recorded response shape."""

import json

import litellm
import pytest
from autodiscovery import agents, llm_usage
from autodiscovery.llm_usage import UsageTracker, configure_ag2_usage_tracking
from autodiscovery.mcts import MCTSNode
from autodiscovery.run import node_messages_for

METADATA = (
    "##### DATASET DESCRIPTION #####\n# garki\n\n## All snippets\n\n[E1] Villages were visited."
)
LOADING = f"Experiment objective: Load the dataset. Here is the dataset metadata:\n\n{METADATA}"


def _tree():
    """A root, the loading experiment (level 1, run), two experiments under it, and one under the first."""
    root = MCTSNode(level=0, node_idx=0, query="root")
    loading = MCTSNode(level=1, node_idx=0, query=LOADING, parent=root)
    loading.messages = [{"name": "user_proxy", "role": "user", "content": LOADING}]
    root.children = [loading]
    nodes = []
    for i, parent in ((0, loading), (1, loading)):
        n = MCTSNode(level=2, node_idx=i, query=f"Hypothesis {i}", parent=parent)
        n.messages = [{"name": "user_proxy", "role": "user", "content": f"Hypothesis {i}"}]
        parent.children.append(n)
        nodes.append(n)
    deep = MCTSNode(level=3, node_idx=0, query="Hypothesis deep", parent=nodes[0])
    return root, [*nodes, deep]


def test_the_context_is_the_first_message_of_every_experiment_and_the_same(monkeypatch):
    root, nodes = _tree()
    firsts = [node_messages_for(root, n, k_parents=10)[0]["content"] for n in nodes]
    assert len(set(firsts)) == 1  # one message for every experiment below the loading one
    assert METADATA in firsts[0] and "Hypothesis" not in firsts[0]
    deep = node_messages_for(root, nodes[2], k_parents=10)
    assert [m["content"].split("\n")[-1] for m in deep[1:]] == ["Hypothesis 0", "Hypothesis deep"]


def _response(prompt_tokens, cached, written=0, model="gpt-6.2-sol"):
    """A litellm response's shape, as an OpenAI model reports a prompt cache hit."""
    return litellm.ModelResponse(
        model=model,
        choices=[{"message": {"role": "assistant", "content": "{}"}}],
        usage={
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 100,
            "total_tokens": prompt_tokens + 100,
            "prompt_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written},
        },
    )


def test_each_agents_prompt_leads_with_its_system_prompt_then_the_same_context(monkeypatch):
    """What reaches the model: for every agent, its own system prompt, then the context message, identical
    from one experiment to the next, before anything that varies."""
    root, nodes = _tree()
    sent = []

    def complete(model, messages, **kw):
        sent.append(messages)
        return _response(1000, 0)

    monkeypatch.setattr(agents.llm, "complete", complete)
    from autogen import ConversableAgent

    for name in ("experiment_programmer", "experiment_reviewer"):
        agent = ConversableAgent(
            name=name,
            system_message=f"You are the {name}.",
            llm_config=agents.get_llm_config("openai/gpt-6.2-sol"),
            human_input_mode="NEVER",
        )
        agent.register_model_client(agents.LiteLLMAG2Client)
        for node in nodes:
            agent.generate_reply(messages=node_messages_for(root, node, k_parents=10))
    contexts = {m[1]["content"] for m in sent}
    assert len(sent) == 6 and len(contexts) == 1 and METADATA in contexts.pop()
    assert [m[0]["content"] for m in sent] == ["You are the experiment_programmer."] * 3 + [
        "You are the experiment_reviewer."
    ] * 3


def test_cached_prompt_tokens_are_recorded_and_priced_at_the_cache_read_rate(monkeypatch, tmp_path):
    tracker = UsageTracker()
    configure_ag2_usage_tracking(tracker)
    try:
        replies = iter([_response(30000, 0, 29000), _response(31000, 29000)])
        monkeypatch.setattr(agents.llm, "complete", lambda model, messages, **kw: next(replies))
        client = agents.LiteLLMAG2Client(
            {"model": "openai/gpt-6.2-sol", "agent_name": "experiment_programmer"}
        )
        for _ in range(2):
            client.create({"messages": [{"role": "user", "content": "hi"}]})
        tracker.save(str(tmp_path))
    finally:
        configure_ag2_usage_tracking(None)
    summary = json.loads((tmp_path / "llm_usage_summary.json").read_text())
    got = summary["by_model"]["gpt-6.2-sol"]
    assert (got["calls"], got["prompt_tokens"], got["cached_prompt_tokens"]) == (2, 61000, 29000)
    assert (got["cache_write_tokens"], got["completion_tokens"]) == (29000, 200)
    r = llm_usage.rates("gpt-6.2-sol")
    want = (
        (1000 + 2000) * r["input"]
        + 29000 * r["cache_read"]
        + 29000 * r["cache_write"]
        + 200 * r["output"]
    )
    assert got["usd"] == pytest.approx(want) and summary["totals"]["usd"] == pytest.approx(want)
    assert r["cache_read"] < r["input"]  # what the cache saves
    assert summary["totals"]["cached_prompt_tokens"] == 29000
    assert summary["pricing"]["source"].startswith("litellm.model_cost (litellm ")
    assert summary["pricing"]["unpriced_models"] == []


def test_anthropic_cache_reads_are_counted_from_its_own_fields():
    usage = {
        "prompt_tokens": 5000,
        "cache_read_input_tokens": 4000,
        "cache_creation_input_tokens": 0,
    }
    assert llm_usage.cache_tokens(usage) == (4000, 0)
    assert llm_usage.cache_tokens({"prompt_tokens": 10}) == (0, 0)


def test_a_model_with_no_price_is_counted_at_zero_and_named():
    tracker = UsageTracker()
    tracker.record_event(
        source="ag2",
        component="agents.chat",
        model="made-up-model",
        prompt_tokens=10,
        completion_tokens=2,
    )
    summary = tracker.get_summary()
    assert summary["totals"]["usd"] == 0 and summary["pricing"]["unpriced_models"] == [
        "made-up-model"
    ]


def test_the_dataset_builds_spend_records_cached_tokens(tmp_path, monkeypatch):
    """The context build's own calls: tokens, cached ones among them, and dollars at the rates, by model."""
    from autodiscovery.context.team import Team, Verdict

    def call(self, name, reply, prompt):
        llm_usage.record_ag2_response_usage(
            _response(2000, 1500)
        )  # as the client does for each response
        return json.dumps({"why": "-", "result": False}), 0.01

    monkeypatch.setattr(Team, "call", call)
    team = Team("openai/gpt-6.2-sol", str(tmp_path), 1.0)
    team.ask("context_classifier", Verdict, "one")
    got = team.cost()["by_model"]["openai/gpt-6.2-sol"]
    assert (got["calls"], got["prompt_tokens"], got["cached_prompt_tokens"]) == (1, 2000, 1500)
    assert got["usd"] == pytest.approx(llm_usage.usd_at_rates("gpt-6.2-sol", 2000, 1500, 0, 100))
    assert got["usd_reported"] == 0.01 and "litellm.model_cost" in team.cost()["pricing"]
