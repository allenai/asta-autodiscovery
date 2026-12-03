import json
import sys
from collections.abc import Callable, Iterable

from autogen import Agent, GroupChat

from autodiscovery.structured_outputs import review_succeeded

#: What one experiment may spend before its revisions stop (--experiment_max_usd).
EXPERIMENT_MAX_USD = 4.5
#: How many times one experiment may be revised (--max_revisions).
MAX_REVISIONS = 3


def agents_spend(agents: Iterable) -> float:
    """What the AG2 agents have spent so far, in USD, as their usage totals say."""
    total = 0.0
    for agent in agents:
        usage = agent.get_total_usage() if hasattr(agent, "get_total_usage") else None
        total += float((usage or {}).get("total_cost", 0.0) or 0.0)
    return total


def may_revise(
    spent: float, max_usd: float, revisions: int = 0, max_revisions: int = MAX_REVISIONS
) -> bool:
    """Whether a rejected experiment that has been revised `revisions` times and has spent `spent` USD may be
    revised again: while it has had fewer than `max_revisions` revisions and has spent less than `max_usd`,
    whichever ends first. An experiment whose spend cannot be measured (its models report no price, so it
    reads $0) is bounded by the count alone. Either cap at 0 disables revision.
    """
    if revisions >= max_revisions or max_usd <= 0:
        return False
    if spent <= 0:
        print(
            "autodiscovery: an experiment's spend reads $0 (its models report no price), so only "
            "--max_revisions bounds its revisions",
            file=sys.stderr,
        )
        return True
    return spent < max_usd


class SpeakerSelector:
    def __init__(
        self,
        max_usd: float = EXPERIMENT_MAX_USD,
        spend: Callable[[GroupChat], float] | None = None,
        max_revisions: int = MAX_REVISIONS,
    ):
        """Track per-experiment retry state for the group chat.

        Args:
            max_usd: What one experiment may spend, in USD, before an experiment the reviewer
                rejects stops being sent back to the reviser for a new plan (and re-run and
                re-reviewed). Revision stops as soon as the reviewer finds nothing blocking;
                a node whose last review rejected it is marked unsuccessful and is not scored.
            max_revisions: How many times one experiment may be revised; revisions stop at
                this count or at `max_usd`, whichever comes first. It alone bounds an
                experiment whose spend cannot be measured.
            spend: What the chat has spent so far (default: its agents' usage totals); the
                experiment's spend is its rise since the experiment began.
        """
        if max_usd < 0:
            raise ValueError(f"max_usd must be >= 0, got {max_usd}")
        if max_revisions < 0:
            raise ValueError(f"max_revisions must be >= 0, got {max_revisions}")
        self.max_usd, self.max_revisions = max_usd, max_revisions
        self.revisions = 0  # of the experiment under way
        self.spend = spend or (lambda groupchat: agents_spend(groupchat.agents))
        self.started_at: float | None = None
        self.code_failure_count = 0

    def select_next_speaker(self, last_speaker: Agent, groupchat: GroupChat) -> Agent | None:
        """Define a customized speaker selection function for the data exploration workflow.

        Args:
            last_speaker: The previous speaker in the conversation
            groupchat: The GroupChat instance containing conversation history

        Returns:
            The next agent to speak or None to end the conversation
        """
        messages = groupchat.messages
        if self.started_at is None:  # the experiment begins: what was spent before is not its
            self.started_at = self.spend(groupchat)

        if last_speaker.name == "user_proxy":
            return groupchat.agent_by_name("experiment_programmer")

        elif last_speaker.name == "experiment_programmer":
            return groupchat.agent_by_name("code_executor")

        elif last_speaker.name == "code_executor":
            return groupchat.agent_by_name("experiment_code_analyst")

        elif last_speaker.name == "experiment_code_analyst":
            # Check if experiment failed based on structured response
            content = messages[-1].get("content", "")
            try:
                response = json.loads(content)
            except json.JSONDecodeError:
                # If JSON parsing fails, treat it as an error
                response = {"success": False, "analysis": "Error parsing response"}
            if not response.get("success", False) and self.code_failure_count < 6:
                self.code_failure_count += 1
                return groupchat.agent_by_name("experiment_programmer")
            else:
                self.code_failure_count = 0
                return groupchat.agent_by_name("experiment_reviewer")

        elif last_speaker.name == "experiment_reviewer":
            content = messages[-1].get("content", "")
            try:
                response = json.loads(content)
            except json.JSONDecodeError:
                response = {"success": False, "feedback": "Error parsing reviewer response"}
            if not review_succeeded(response, default=True) and may_revise(
                self.spend(groupchat) - self.started_at,
                self.max_usd,
                self.revisions,
                self.max_revisions,
            ):
                self.revisions += 1
                return groupchat.agent_by_name("experiment_reviser")
            else:
                self.started_at, self.revisions = None, 0  # the next experiment begins afresh
                return groupchat.agent_by_name("experiment_generator")

        if last_speaker.name == "experiment_reviser":
            return groupchat.agent_by_name("experiment_programmer")

        elif last_speaker.name == "experiment_generator":
            return None

        return None
