"""Reviewer severity: only blocking problems fail a review."""

import json
from types import SimpleNamespace

from autodiscovery.structured_outputs import ExperimentReviewer, review_succeeded, review_text
from autodiscovery.transitions import SpeakerSelector


def test_blocking_decides_success_over_the_flag():
    assert review_succeeded({"blocking": [], "limitations": ["small n"], "success": False})
    assert not review_succeeded({"blocking": ["wrong weight"], "success": True})
    assert review_succeeded(
        {"blocking": ["  "], "success": False}
    )  # blank entries are not problems


def test_reviews_without_blocking_fall_back_to_success():
    assert review_succeeded({"success": True})
    assert not review_succeeded({"success": False})
    assert not review_succeeded({})
    assert review_succeeded({}, default=True)


def test_review_text_appends_limitations():
    text = review_text({"feedback": "Fine.", "limitations": ["only 12 clusters", ""]})
    assert text == "Fine.\n\nLimitations:\n- only 12 clusters"
    assert review_text({"feedback": "Fine."}) == "Fine."


def test_schema_has_both_lists():
    fields = ExperimentReviewer.model_json_schema()["properties"]
    assert {"blocking", "limitations", "feedback", "success"} <= set(fields)


class _Chat:
    def __init__(self, content):
        self.messages = [{"content": json.dumps(content)}]

    def agent_by_name(self, name):
        return name


def _next(content, max_usd=2.0):
    spent = iter([0.0, 0.5])  # when the experiment begins, and at its review
    sel = SpeakerSelector(max_usd=max_usd, spend=lambda chat: next(spent))
    return sel.select_next_speaker(SimpleNamespace(name="experiment_reviewer"), _Chat(content))


def test_limitations_only_does_not_revise():
    assert (
        _next({"blocking": [], "limitations": ["x"], "feedback": "", "success": False})
        == "experiment_generator"
    )


def test_blocking_revises():
    assert (
        _next({"blocking": ["x"], "limitations": [], "feedback": "redo", "success": True})
        == "experiment_reviser"
    )


def test_the_reviewer_tells_a_fixable_problem_from_what_the_data_cannot_establish():
    from autodiscovery.agents import reviewer_system_message

    prompt = reviewer_system_message()
    assert "a problem a revision can fix" in prompt
    assert "what these data cannot establish" in prompt and "inconclusive" in prompt
    assert "If no revision could, it is a limitation" in prompt
