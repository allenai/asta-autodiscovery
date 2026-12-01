# Hypothesis Generation

Every node in the search tree is a single **hypothesis** paired with an
**experiment plan**: a plain-language description of the analysis that would
test it. This page explains where those come from and how an experiment is
carried out.

## The agents

A team of LLM agents with fixed roles handles each experiment
(`autodiscovery/agents.py`):

| Agent | Job |
|---|---|
| `experiment_generator` | Proposes new hypotheses and experiment plans |
| `experiment_programmer` | Writes Python code that implements the plan |
| `code_executor` | Runs the code in a sandbox and returns its output (plots are described by a vision model) |
| `experiment_code_analyst` | Reads the output, decides whether the code worked, and summarizes the result |
| `experiment_reviewer` | Checks whether the plan was followed and the hypothesis was actually tested |
| `experiment_reviser` | Rewrites the plan if the reviewer rejects it |

All agents except the code executor use `--model`. The belief model, covered
in [Surprisal](surprisal.md), is separate and set with `--belief_model`.

## How proposals are made

The `experiment_generator` is asked for exactly `--k_experiments` (default 8)
proposals at a time, returned as structured JSON:

```json
{
  "experiments": [
    {
      "hypothesis": "Among patients over 65, higher X is associated with lower Y.",
      "experiment_plan": "Filter to age > 65, fit a regression of Y on X controlling for ..."
    }
  ]
}
```

### What makes a good proposal

Following the [AutoDiscovery paper](overview.md#background), a hypothesis is a
statement of a **relationship** among **variables** under a **context**. For
example, "*among patients over 65* (context), *higher X* is associated with
*lower Y* (relationship between variables)". The goal is hypotheses that are
**surprising but verifiable** using the dataset.

The generator's instructions are built around that structure. It is told to:

- pick a **context**: a subset of the data to focus on, such as one value of a
  categorical column,
- choose interesting **variables**, including new ones derived from existing
  columns, and
- propose **relationships** between them that a robust statistical test can
  check. When there are several datasets, it is encouraged to join across them.

It also has a few ground rules:

- **Testable with the data provided.** Each hypothesis must be a falsifiable
  statement that the experiment can test, using only the given datasets. No
  synthetic data or invented columns.
- **Creative and self-contained.** Each proposal stands alone. Earlier
  proposals are inspiration, not something to repeat.

If you pass `--user_query`, it is added to the generator's instructions so
proposals stay on the topic you care about.

> **Note:** The paper describes two separate agents: an experiment generator
> that proposes a plan, and a hypothesis generator that predicts its outcome.
> Here a single `experiment_generator` writes both, hypothesis first by
> default. `--experiment_first` reverses the order to match the paper: the
> experiment plan is written first and the hypothesis is derived from it.

### Proposals come from the parent's results

Proposals are made **at the end of each experiment**, by the same agent team
that just ran it. So every node's proposals are informed by:

- the dataset-loading step, which is always included so agents know the data
  layout,
- up to `--k_parents` (default 10) ancestor experiments on the path back to
  the root, shown as "previous exploration", and
- the experiment that just finished.

The proposals are stored on the node as its **untried experiments**. They
become the candidates for that node's children.

If a node runs out of untried experiments and is selected again, the generator
is called again. This time it is shown the list of experiments already tried
and asked for new ones. To turn this off, pass `--no-allow_generate_experiments`.

## Running one experiment

When the [tree search](tree_search.md) picks a node to grow, one of its
untried experiments is chosen **at random** and becomes a new child node. The
agents then take turns in a fixed order (`autodiscovery/transitions.py`):

```mermaid
flowchart TD
    Q[Experiment query] --> P[Programmer writes code]
    P --> E[Code executor runs it]
    E --> A{Analyst:<br/>did it work?}
    A -- "no (up to 6 retries)" --> P
    A -- yes --> V{Reviewer:<br/>was the plan<br/>followed?}
    V -- "blocking, while the count<br/>and the spend allow" --> X[Reviser rewrites plan] --> P
    V -- yes --> G[Generator proposes the<br/>next k experiments]
    G --> D[Done]
```

- Code that fails is sent back to the programmer up to **6** times.
- The reviewer sorts each problem it finds. One that a revision can fix and that makes a result
  unreliable is **blocking**. What the data cannot establish, however the analysis is revised (a
  variable not measured, too few cases, a design that cannot separate two explanations), is a
  **limitation**: the experiment concludes with it stated, or as inconclusive, and is not sent back
  for it.
- An experiment with a blocking problem is revised, re-run and re-reviewed until the reviewer finds
  nothing blocking, or it has been revised `--max_revisions` times (default 3), or it has spent
  `--experiment_max_usd` (default $4.50, about a first attempt and three revisions in recent runs),
  its agents and any external harness together: whichever comes first. An experiment whose models
  report no price is bounded by the count alone (a warning says so); an unknown price never means
  no revisions. Either cap at 0 disables revision. The node's hypothesis is then updated to the
  revised version.
- The node counts as **successful** only if the reviewer approves it. Only
  successful nodes are scored for surprisal (see [Surprisal](surprisal.md)).

## Prompt caching and what a run costs

Every experiment below the first is given the same first message: the dataset-loading experiment's
context, which holds the dataset metadata and its description (with a dataset built from documents,
every passage of them; about 42,000 tokens for the Garki report). Each agent's request is its own system
prompt, then that message, then what varies (the contexts on the path to the experiment, then its
query), so the provider's prompt cache reuses the system prompt and the context from one experiment to
the next. OpenAI models cache such a prefix by themselves; for Anthropic models each request marks the
system prompt and its last message for caching. The cache is per agent: the system prompts differ, so
each agent writes the context to the cache once and reads it after.

`llm_usage_summary.json` gives, in total and by model, agent, node and component: `calls`,
`prompt_tokens` (all of them), `cached_prompt_tokens` (read from the cache), `cache_write_tokens`,
`completion_tokens`, `reasoning_tokens`, and `usd`: fresh prompt tokens at the model's input rate,
cached ones at its cache-read rate, written ones at its cache-write rate (the input rate where none is
listed) and completion tokens at its output rate, from litellm's price table. Its `pricing` block names
that source and litellm's version, the rates used per model, and any model the table has no price for
(counted at $0). A dataset built from documents keeps the same figures for its own calls in
`.context/build.json` under `cost.by_model`.

## The first node: loading the data

The tree's root is a placeholder. Its only child (level 1) is a fixed
**dataset-loading** experiment built from your dataset metadata. It loads the
files and, with `--run_eda`, also runs exploratory data analysis. This node
is not scored. Its job is to produce the first batch of real hypotheses.

You can skip LLM generation for that first batch by passing a JSON file of
your own proposals with `--warmstart_experiments`. `--n_warmstart N` makes the
search run N experiments straight off the data-loading node before the normal
selection rules take over.

## After the run: deduplication

Separate branches of the tree often arrive at near-identical hypotheses. With
`--dedupe`, the saved results are clustered by embedding similarity
(`--embedding_model`), and an LLM decides which hypotheses in a cluster are
really the same. The search itself is unaffected; this only cleans up the
output.

## In the code

| What | Where |
|---|---|
| The agent team and the generator's instructions | [`agents.get_agents`][autodiscovery.agents.get_agents] |
| Proposal format | [`structured_outputs.ExperimentList`][autodiscovery.structured_outputs.ExperimentList] |
| Picking an untried proposal, or asking for more | [`mcts.MCTSNode.get_next_experiment`][autodiscovery.mcts.MCTSNode.get_next_experiment] |
| Order in which agents take turns, and the retry limits | [`transitions.SpeakerSelector.select_next_speaker`][autodiscovery.transitions.SpeakerSelector.select_next_speaker] |
| Reading results and new proposals back onto the node | [`mcts.MCTSNode.read_experiment_from_messages`][autodiscovery.mcts.MCTSNode.read_experiment_from_messages] |
| Ancestor context given to the agents | [`mcts.MCTSNode.get_path_context`][autodiscovery.mcts.MCTSNode.get_path_context] |
| Post-run deduplication | [`deduplication.dedupe`][autodiscovery.deduplication.dedupe] |
