"""Tests for per-agent prompt overrides and the configurable review loop."""

import json
from types import SimpleNamespace

import pytest
from autodiscovery.agents import PROMPTABLE_AGENTS, get_agents, read_prompt_overrides
from autodiscovery.args import ArgParser
from autodiscovery.transitions import SpeakerSelector

_MODEL = "openai/gpt-4o"
_REQUIRED = [
    "--dataset_metadata",
    "m.json",
    "--out_dir",
    "o",
    "--work_dir",
    "w",
    "--n_experiments",
    "1",
]


def _agents(tmp_path, **kw):
    return get_agents(str(tmp_path / "work"), model_name=_MODEL, vision_model=_MODEL, **kw)


def test_append_adds_text_after_the_built_in_prompt(tmp_path) -> None:
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "experiment_reviewer.md").write_text("Also check the statistics.\n")

    base = _agents(tmp_path)
    changed = _agents(tmp_path, prompt_dir=str(prompts))

    reviewer = changed["experiment_reviewer"].system_message
    assert reviewer.startswith(base["experiment_reviewer"].system_message)
    assert reviewer.endswith("\n\nAlso check the statistics.")
    # Agents without a file keep their built-in prompt.
    for name in PROMPTABLE_AGENTS:
        if name != "experiment_reviewer":
            assert changed[name].system_message == base[name].system_message


def test_replace_uses_the_file_instead_of_the_built_in_prompt(tmp_path) -> None:
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "experiment_code_analyst.replace.md").write_text("Only this.")

    agents = _agents(tmp_path, prompt_dir=str(prompts))

    assert agents["experiment_code_analyst"].system_message == "Only this."


def test_non_markdown_files_are_ignored(tmp_path) -> None:
    (tmp_path / "notes.txt").write_text("not a prompt")
    (tmp_path / "experiment_reviser.md").write_text("x")

    assert read_prompt_overrides(str(tmp_path)) == {"experiment_reviser": ("append", "x")}


@pytest.mark.parametrize(
    ("files", "message"),
    [
        (["experiment_reviewr.md"], "unrecognized prompt file"),
        (["code_executor.md"], "unrecognized prompt file"),
        (["experiment_reviewer.md", "experiment_reviewer.replace.md"], "both"),
    ],
)
def test_bad_prompt_directories_fail_loudly(tmp_path, files, message) -> None:
    for name in files:
        (tmp_path / name).write_text("x")

    with pytest.raises(ValueError, match=message):
        read_prompt_overrides(str(tmp_path))


def test_missing_prompt_directory_fails(tmp_path) -> None:
    with pytest.raises(ValueError, match="not found"):
        read_prompt_overrides(str(tmp_path / "nope"))


class _Chat:
    """The slice of GroupChat that SpeakerSelector uses."""

    def __init__(self):
        self.messages = []

    def agent_by_name(self, name):
        return SimpleNamespace(name=name)


_REVIEWER = SimpleNamespace(name="experiment_reviewer")


def _review(selector, chat, success):
    chat.messages.append({"content": json.dumps({"success": success, "feedback": "f"})})
    return selector.select_next_speaker(_REVIEWER, chat).name


class _Spend:
    """A chat's spend so far, as the stand-in for its agents' usage totals: each review costs `step`."""

    def __init__(self, step):
        self.usd, self.step = 0.0, step

    def __call__(self, chat):
        return self.usd


def _begin(selector, chat):
    """The experiment begins: the chat's first turn, from the user proxy."""
    return selector.select_next_speaker(SimpleNamespace(name="user_proxy"), chat)


def _review_paid(selector, chat, spend, success):
    spend.usd += spend.step
    return _review(selector, chat, success)


@pytest.mark.parametrize(("step", "revisions"), [(0.5, 3), (0.9, 2), (3.0, 0)])
def test_the_spend_cap_ends_revisions(step, revisions) -> None:
    """A rejected experiment is revised while it has spent less than its cap ($2), here before the count."""
    spend = _Spend(step)
    selector, chat = SpeakerSelector(max_usd=2.0, spend=spend, max_revisions=10), _Chat()
    _begin(selector, chat)
    for _ in range(revisions):
        assert _review_paid(selector, chat, spend, success=False) == "experiment_reviser"
    # At the cap: the experiment proceeds despite the rejection.
    assert _review_paid(selector, chat, spend, success=False) == "experiment_generator"
    # The next experiment begins afresh, from what has been spent by then.
    _begin(selector, chat)
    assert _review_paid(selector, chat, spend, success=False) == (
        "experiment_reviser" if step < 2 else "experiment_generator"
    )


@pytest.mark.parametrize("max_revisions", [0, 1, 3])
def test_the_count_ends_revisions_while_the_spend_still_allows(max_revisions) -> None:
    spend = _Spend(0.01)
    selector = SpeakerSelector(max_usd=2.0, spend=spend, max_revisions=max_revisions)
    chat = _Chat()
    _begin(selector, chat)
    for _ in range(max_revisions):
        assert _review_paid(selector, chat, spend, success=False) == "experiment_reviser"
    assert _review_paid(selector, chat, spend, success=False) == "experiment_generator"
    # The count is per experiment: the next one may be revised again.
    _begin(selector, chat)
    assert _review_paid(selector, chat, spend, success=False) == (
        "experiment_reviser" if max_revisions else "experiment_generator"
    )


def test_an_experiment_whose_spend_reads_zero_is_revised_up_to_the_count(capsys) -> None:
    """An unknown price leaves the count in force; it never means no revisions."""
    selector, chat = SpeakerSelector(max_usd=2.0, spend=lambda chat: 0.0, max_revisions=2), _Chat()
    _begin(selector, chat)
    assert _review(selector, chat, success=False) == "experiment_reviser"
    assert _review(selector, chat, success=False) == "experiment_reviser"
    assert _review(selector, chat, success=False) == "experiment_generator"
    assert "only --max_revisions bounds its revisions" in capsys.readouterr().err


def test_a_spend_cap_of_zero_disables_revision_even_at_an_unknown_price() -> None:
    selector, chat = SpeakerSelector(max_usd=0.0, spend=lambda chat: 0.0), _Chat()
    _begin(selector, chat)
    assert _review(selector, chat, success=False) == "experiment_generator"


def test_accepted_experiments_proceed_without_revision() -> None:
    spend = _Spend(0.1)
    selector, chat = SpeakerSelector(max_usd=2.0, spend=spend), _Chat()
    assert _review_paid(selector, chat, spend, success=True) == "experiment_generator"


def test_the_default_caps() -> None:
    assert (SpeakerSelector().max_usd, SpeakerSelector().max_revisions) == (4.5, 3)
    args = ArgParser().parse_args(_REQUIRED)
    assert (args.experiment_max_usd, args.max_revisions) == (4.5, 3)
    assert args.prompt_dir is None
    assert ArgParser().parse_args([*_REQUIRED, "--max_revisions", "5"]).max_revisions == 5


def test_a_negative_cap_is_rejected() -> None:
    with pytest.raises(ValueError):
        SpeakerSelector(max_usd=-1)
    with pytest.raises(ValueError):
        SpeakerSelector(max_revisions=-1)
    with pytest.raises(SystemExit):
        ArgParser().parse_args([*_REQUIRED, "--experiment_max_usd", "-1"])
    with pytest.raises(SystemExit):
        ArgParser().parse_args([*_REQUIRED, "--max_revisions", "-1"])
