"""The three agents that read the documents: a writer, a classifier and an auditor, built as the experiment
agents are.

The writer picks passages and writes the description. The classifier reads one passage at a time and names the
sentences in it that state a result (and, for the description, says of one sentence whether it does). The
auditor, a model of another provider, reads everything the run will be given at the end and quotes any result
still in it. They are AG2 agents on
AutoDiscovery's own model client, so they take models, structured replies and ``--prompt_dir`` overrides
(``context_writer.md``, ``context_classifier.md``, ``context_auditor.md``; ``.replace.md`` to replace) the way
the experiment agents do.

Nothing here is a conversation: `Team.ask` is one question and one structured reply. Every reply is kept
under the cache directory, keyed by agent, prompt, model and the pass it was asked in, so building the same
context again replays what was paid for. What has been paid is kept there too (``spend.json``), and no call
starts once the cap is reached by every build in that directory together.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

TOPIC = Literal[
    "provenance",
    "units_and_linkage",
    "sampling_design",
    "measurement",
    "codebook",
    "missingness",
    "dependence",
    "limitations",
    "analysis_precedents",
]

RESULT = (
    "A RESULT is a finding: something the documents found out, by analysing the data, about the population or "
    "the questions the data are used for. That is: an estimate of a characteristic of the population "
    "(prevalence, incidence, a rate, a mean, the share of people with some trait), an association, comparison, "
    "difference, trend or effect, a conclusion or interpretation of such findings, a hypothesis the authors "
    'tested or expected ("we hypothesized that X increases Y"), and a method justified by citing such a '
    'finding ("because prevalence was lower in X, we stratified by X").\n\n'
    "These are NOT results, even with numbers in them: how the study was designed and done, namely its areas, "
    "villages and clusters and how they were chosen, its phases and their dates, the interventions applied "
    "(what, where, when, at what dose and on what schedule), sampling, survey schedules and intervals, "
    "eligibility, procedures, assays, cutoffs and definitions, the choice of a method, material or site, counts "
    "of what was collected, examined, registered or treated, response rates, statistical methods and software; "
    "the data's quality and limits (measurement error and its sources, reporting or recall bias, completeness, "
    "misreported ages and dates, laboratory quality control and agreement, what a measure can and cannot "
    "distinguish); and the title or caption of a figure or table that only says what it shows. Judge what a "
    "sentence states, not what might be read into it: a choice of method, material or site, or an intention, "
    "is not a finding."
)
SPECIFIC = (
    "Each reason is kept with the sentence it removes, for the people who check the redaction, so it must be "
    "specific to that sentence: name the result it reports (the quantity, estimate, comparison, trend, effect "
    "or conclusion, and of whom or what). A reason that says only that it states, reports or implies a result "
    "or a finding tells them nothing."
)
UNSURE = (
    "When unsure whether a sentence reports a finding, treat it as one: hiding a harmless sentence costs the "
    "analyst little, while a single result let through defeats the analysis. That is for findings only: a "
    "sentence about how the study was designed or done is not a result, however it might be read."
)
WRITER = (
    "You prepare the documentation an automated analyst reads before analysing a dataset. It must say how "
    "the data were produced and are organised, in the source documents' own words, and must not reveal "
    "what the documents found. You only choose and label passages and write a short description from "
    "them; you never reword a passage and add nothing from your own knowledge. Never name a person.\n\n"
    + RESULT
)
CLASSIFIER = (
    "You redact the documentation of a dataset before an automated analyst reads it: the analyst must not learn "
    "what the documents found, and needs everything about how the data were produced. You are shown one passage "
    "at a time, cut into numbered sentences (a table into numbered rows), and list the number of each sentence "
    "that states or implies a result, with its reason; only those sentences are removed, the rest of the "
    "passage stays. Asked about one sentence or heading alone, you say whether it states or implies a result. "
    + SPECIFIC
    + " "
    + UNSURE
    + "\n\n"
    + RESULT
)
AUDITOR = (
    "You audit documentation that an automated analyst will read before analysing a dataset. It must not "
    "reveal any result. Sentences already removed show as [removed: result statement]. List every sentence in "
    "it that states or implies a result, quoting its exact text, and nothing else; when there is none, return "
    "an empty list. " + SPECIFIC + " " + UNSURE + "\n\n" + RESULT
)
AGENTS = ("context_writer", "context_classifier", "context_auditor")
BUILT_IN = dict(zip(AGENTS, (WRITER, CLASSIFIER, AUDITOR), strict=True))


class Pick(BaseModel):
    """A passage the writer keeps: its ID and its topic."""

    id: str
    topic: TOPIC


class Picks(BaseModel):
    picks: list[Pick]


class Flag(BaseModel):
    """A sentence the classifier says states a result: its number in the passage, and why."""

    sentence: int
    why: str = Field(
        description="The result this sentence reports, specifically: what quantity, comparison, trend, "
        "effect or conclusion, and of whom or what"
    )


class Flags(BaseModel):
    results: list[Flag]


class Verdict(BaseModel):
    """The classifier's answer about one passage: why, then whether it reports a result."""

    why: str
    result: bool


class Finding(BaseModel):
    """What the auditor flags: where (a passage's ID, or description), the exact text, and why."""

    where: str
    quote: str
    why: str = Field(
        description="The result this sentence reports, specifically: what quantity, comparison, trend, "
        "effect or conclusion, and of whom or what"
    )


class Audit(BaseModel):
    findings: list[Finding]


class Sentence(BaseModel):
    text: str
    cites: list[str]


class Section(BaseModel):
    heading: str
    sentences: list[Sentence]


class Description(BaseModel):
    sections: list[Section]


PRICING = "litellm.model_cost: input, cache-read, cache-write and output rates per token"


class BudgetExceeded(RuntimeError):
    """The build reached its spend cap; nothing further is called. What was paid for is kept."""


class Team:
    def __init__(
        self,
        model: str,
        cache_dir: str,
        max_usd: float,
        prompt_dir: str | None = None,
        audit_model: str | None = None,
    ):
        self.model, self.cache_dir, self.max_usd, self.prompt_dir = (
            model,
            cache_dir,
            max_usd,
            prompt_dir,
        )
        self.audit_model = audit_model or default_audit_model(model)
        self.models = {
            "context_writer": model,
            "context_classifier": model,
            "context_auditor": self.audit_model,
        }
        self.usd, self.calls, self.cached = 0.0, 0, 0
        self.stages: dict[str, dict] = {}  # what each stage paid: {usd, calls, cached_calls}
        self.by_model: dict[
            str, dict
        ] = {}  # each model's calls, tokens (cached ones too) and dollars
        self.spend_path = os.path.join(cache_dir, "spend.json")
        # what earlier builds paid for the replies kept here: the cap is over them all
        self.before = 0.0
        if os.path.exists(self.spend_path):
            with open(self.spend_path) as f:
                self.before = float(json.load(f)["usd"])
        self.warned: set[str] = set()
        self._lock = threading.Lock()
        self._agents: dict = {}
        self.prompts = effective_prompts(prompt_dir)

    def _agent(self, name: str, reply: type[BaseModel]):
        """The agent `name` answering in the shape `reply`, made on first use in this thread.

        One per thread, because `call` reads a reply's cost off the agent's running total.
        """
        from autogen import ConversableAgent

        from autodiscovery.agents import LiteLLMAG2Client, config_for_agent, get_llm_config

        with self._lock:
            key = (name, reply.__name__, threading.get_ident())
            if key not in self._agents:
                agent = ConversableAgent(
                    name=name,
                    llm_config=config_for_agent(
                        get_llm_config(self.models[name]), name, response_format=reply
                    ),
                    system_message=self.prompts[name],
                    human_input_mode="NEVER",
                )
                agent.register_model_client(LiteLLMAG2Client)
                self._agents[key] = agent
            return self._agents[key]

    def call(self, name: str, reply: type[BaseModel], prompt: str) -> tuple[str | None, float]:
        """One reply of agent `name` to `prompt`: (its text, None if there is none; what it cost in USD)."""
        agent = self._agent(name, reply)
        before = (agent.get_total_usage() or {}).get("total_cost", 0.0)
        text = agent.generate_reply(messages=[{"role": "user", "content": prompt}])
        if isinstance(text, dict):
            text = text.get("content")
        return text, (agent.get_total_usage() or {}).get("total_cost", 0.0) - before

    def ask[T: BaseModel](
        self, name: str, reply: type[T], prompt: str, key: str = "", stage: str | None = None
    ) -> T:
        """Agent `name`'s answer to `prompt`, as a `reply`. `key` tells apart asks of the same prompt that must
        each be a fresh reply (a pass of the classifier), and is not sent; `stage` is what the cost is counted
        under (default: the agent's name).
        """
        model, stage = self.models[name], stage or name
        h = hashlib.sha256()
        for part in (
            name,
            reply.__name__,
            model,
            self.prompts[name],
            prompt,
            *([key] if key else []),
        ):
            h.update(part.encode() + b"\0")
        path = os.path.join(self.cache_dir, h.hexdigest()[:2], h.hexdigest() + ".json")
        if os.path.exists(path):
            with self._lock:
                self.cached += 1
                self._stage(stage)["cached_calls"] += 1
            with open(path) as f:
                return reply.model_validate_json(f.read())
        out = None
        for _ in range(2):  # a reply not in the shape asked for is asked for once more
            with self._lock:
                if self.before + self.usd >= self.max_usd:
                    raise BudgetExceeded(
                        f"spend cap reached (${self.before + self.usd:.2f} of ${self.max_usd:.2f}, over every "
                        f"build in this directory) before a call to {model}; run again with a higher "
                        "--context_max_usd to resume (paid replies are kept)"
                    )
            from autodiscovery.llm_usage import capture_usage

            with capture_usage() as got:
                text, usd = self.call(name, reply, prompt)
            self._paid(usd, stage, model, got)
            try:
                out = reply.model_validate_json(text) if isinstance(text, str) else None
            except ValidationError:
                out = None
            if out is not None:
                break
        if out is None:
            raise RuntimeError(
                f"the {name} agent ({model}) twice gave no reply in the shape {reply.__name__}"
            )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}"
        with open(tmp, "w") as f:
            f.write(out.model_dump_json())
        os.replace(tmp, path)  # atomic: a killed build never leaves half a reply
        return out

    def _stage(self, stage: str) -> dict:
        return self.stages.setdefault(stage, {"usd": 0.0, "calls": 0, "cached_calls": 0})

    def _paid(self, usd: float, stage: str, model: str, usage: list[dict] | None = None) -> None:
        """Count a paid call (`usd` as litellm reported it; `usage`, the responses' token counts), and keep the
        running total beside the replies.
        """
        from autodiscovery.llm_usage import cache_tokens, usd_at_rates

        with self._lock:
            self.calls += 1
            self.usd += usd
            self._stage(stage)["calls"] += 1
            self._stage(stage)["usd"] += usd
            tokens = self.by_model.setdefault(
                model,
                {
                    "calls": 0,
                    "prompt_tokens": 0,
                    "cached_prompt_tokens": 0,
                    "cache_write_tokens": 0,
                    "completion_tokens": 0,
                    "usd_reported": 0.0,
                    "usd": 0.0,
                },
            )
            tokens["calls"] += 1
            tokens["usd_reported"] += usd
            for u in usage or []:
                raw = u.get("usage") or {}
                prompt, completion = (
                    int(raw.get("prompt_tokens") or 0),
                    int(raw.get("completion_tokens") or 0),
                )
                cached, written = cache_tokens(raw)
                tokens["prompt_tokens"] += prompt
                tokens["cached_prompt_tokens"] += cached
                tokens["cache_write_tokens"] += written
                tokens["completion_tokens"] += completion
                tokens["usd"] += usd_at_rates(model, prompt, cached, written, completion) or 0.0
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp = f"{self.spend_path}.{os.getpid()}"
            with open(tmp, "w") as f:
                json.dump({"usd": self.before + self.usd}, f)
            os.replace(tmp, self.spend_path)
            warn = usd == 0 and model not in self.warned
            if warn:
                self.warned.add(model)
        if warn:
            print(
                f"auto-discovery: a call to {model} cost $0 as reported (litellm may have no price for "
                "it), so --context_max_usd cannot be enforced for it",
                file=sys.stderr,
            )

    def cost(self) -> dict:
        """What this build paid (`usd`), by stage, and what every build in this directory has (`total_usd`)."""
        return {
            "model": self.model,
            "audit_model": self.audit_model,
            "usd": round(self.usd, 4),
            "total_usd": round(self.before + self.usd, 4),
            "calls": self.calls,
            "cached_calls": self.cached,
            "max_usd": self.max_usd,
            "stages": {k: {**v, "usd": round(v["usd"], 4)} for k, v in sorted(self.stages.items())},
            # this build's calls by model: tokens as the providers reported them, cached prompt tokens among
            # them; usd at the model's input, cache-read, cache-write and output rates (usd_reported: litellm's
            # own cost of each response, which the cap counts)
            "by_model": {
                m: {**v, "usd": round(v["usd"], 6), "usd_reported": round(v["usd_reported"], 6)}
                for m, v in sorted(self.by_model.items())
            },
            "pricing": PRICING,
        }


def effective_prompts(prompt_dir: str | None = None) -> dict[str, str]:
    """Each agent's system prompt: the built-in one, with ``--prompt_dir``'s ``<agent>.md`` added to its end or
    ``<agent>.replace.md`` used instead.
    """
    prompts = dict(BUILT_IN)
    if prompt_dir:
        from autodiscovery.agents import read_prompt_overrides

        for name, (mode, text) in read_prompt_overrides(prompt_dir).items():
            if name in prompts:
                prompts[name] = text if mode == "replace" else f"{prompts[name]}\n\n{text}"
    return prompts


def default_audit_model(model: str) -> str:
    """The auditor's model when none is given: one of another provider than `model`'s."""
    from autodiscovery.llm import provider_of

    return (
        "openai/gpt-6.2-sol" if provider_of(model) == "anthropic" else "anthropic/claude-sonnet-5-5"
    )
