# Changelog

All notable changes to the published packages — [`asta-autodiscovery`][pypi]
(the `auto-discovery` CLI), `asta-autodiscovery-modal`, and
`asta-code-execution` — are recorded here. This project follows
[Semantic Versioning](https://semver.org/).

[pypi]: https://pypi.org/project/asta-autodiscovery/

## 2.0.1

**The `auto-discovery` CLI now runs on Windows.** No command line needs to
change.

### Fixed: the CLI runs on Windows

On 2.0.0 every experiment failed on Windows. Each cause is fixed:

- Datasets are linked into the working directory with a symlink, then a hard
  link, then a copy. Windows refuses symlinks without Developer Mode or an
  administrator token, and 2.0.0 stopped there with `WinError 1314`.
- The working-directory path at the top of each code cell is written as a
  Python literal. A path such as `C:\Users\...` was a syntax error in every
  cell.
- The `process` backend finds its sandbox's Python in `Scripts\python.exe` and
  joins `PATH` and `PYTHONPATH` with the platform's separator. Experiment code
  installs a package with a command taken from the environment, where it used
  a shell script.
- CSV column names are read as UTF-8. Read in Windows' default encoding, a
  header such as `température` reached the model garbled.
- The results CSV is written as UTF-8, and printing a character the console
  cannot encode no longer ends the run. Windows' default encoding cannot hold
  the symbols model text is full of (χ², ≥, →).

If the `auto-discovery` launcher is blocked on a managed machine, run the same
CLI as `python -m autodiscovery.easy`.

### Fixed: the `process` backend no longer needs uv

Without [uv](https://docs.astral.sh/uv/) the sandbox is built with Python's own
`venv` and pip. 2.0.0 failed every experiment with `uv is required for
ProcessIPythonBackend`, and the run carried on. uv is still used when it is
installed, because it is faster, and it is found when the CLI was started by
`uv run` or `uv tool run` even if it is not on `PATH`.

`--backend process` and `--backend local` also run one trivial cell before the
first model call, and the run stops with the error if it fails. On 2.0.0 a run
on a machine that could not run code carried on, and each failure was recorded
as an experiment until the budget was spent.

A run now builds one sandbox. 2.0.0 built a new one, installing numpy, pandas,
scipy and the rest, for every worker thread of every batch.

### Fixed: with more than one thread, cells could not find the data

`--n_threads` and `--batch_size` both default to 2, and each worker thread runs
its cells in a directory of its own. The datasets were linked only into the
directory the first cell ran in, so on every platform the cells of later batches
found no data and failed. They are now linked into each thread's directory.

### Changed: Python 3.12 is supported

`requires-python` is `>=3.12` for the published packages, where it was `>=3.13`.

### Fixed: installing on Python 3.14

`matplotlib` is required as `>=3.10`, where it was pinned to 3.10.0. That
release has no wheels for Python 3.14, so pip built it from source, and on
Windows the result could not be imported.

### Changed: `seaborn` is installed with the CLI

Model-written plotting code often imports seaborn. The `process` sandbox
already had it; `--backend local`, which runs cells in the CLI's own
environment, did not, so those cells failed and had to be retried.

### Changed: the CLI deletes its working directory

The temporary directory holding the dataset links, or copies, is removed when
the run ends. 2.0.0 left it in the system temp directory. Files that experiment
code wrote there go with it.
The run's `metadata.json` is also written to `<out_dir>`,
so `python -m autodiscovery.report <out_dir>` still finds the run's name,
description and datasets afterwards.

### Changed: the reviewer fails an experiment only when its main result is unsound

The experiment reviewer used to reject an experiment for any gap it found, such
as a missing secondary diagnostic. It now
fails an experiment only when the hypothesis was not tested, the code does not
do what the analysis claims, the results are misreported, or the method is
invalid. Other gaps go in its feedback and the experiment is kept.

### Changed: `asta-autodiscovery` requires `asta-code-execution` 2.0.1 or later

The two are released together and 2.0.1 of one does not work with 2.0.0 of the
other. Without the bound, `pip install --upgrade asta-autodiscovery` kept an
installed `asta-code-execution` 2.0.0, and the `process` backend failed to
start.

### Removed: the `install-package` script in the `process` sandbox

Experiment code installs a package with the command in the
`CODE_EXECUTION_INSTALL_COMMAND` environment variable, which needs no shell.
The `install-package` shell script that 2.0.0 put on a cell's `PATH` is gone;
the prompt no longer mentioned it and it could not work on Windows.

## 2.0.0

**Every run must now name its model.** A command line that relied on the 1.x
default stops at startup with `No model chosen`; add
`--model <provider>/<model>` or export `AUTODISCOVERY_MODEL`. See below.

### Breaking: there is no default model; choosing one is required

`--model` no longer defaults to `vertex_ai/gemini-3.7-flash`. Choose a model on
the command line or with the new `AUTODISCOVERY_MODEL` environment variable; a
run with neither stops at startup with `No model chosen`, before any directory
is created or model called.

- `--belief_model` and `--vision_model` default to `--model` instead of to a
  fixed Gemini model (environment: `AUTODISCOVERY_BELIEF_MODEL`,
  `AUTODISCOVERY_VISION_MODEL`).
- `--embedding_model` no longer defaults to `openai/text-embedding-3-large`. It
  is required, and validated, only with `--dedupe` (environment:
  `AUTODISCOVERY_EMBEDDING_MODEL`), so chat-only providers such as Anthropic no
  longer need an OpenAI key they never use.
- `openai`, `anthropic` and `azure` (Azure OpenAI) credentials are checked at
  startup the way Vertex's settings already were: a missing `OPENAI_API_KEY`,
  `ANTHROPIC_API_KEY`, or `AZURE_API_KEY`/`AZURE_API_BASE` is a named flag error
  rather than an auth failure on the first call.
- `anthropic/` models are issued one sample per request. Anthropic's Messages
  API has no `n`; litellm dropped it silently, so a five-sample belief request
  came back as a single sample.
- `azure/<deployment>` gets the same reasoning-model handling as `openai/`
  (no temperature, eight samples per request) when the deployment is named
  after the model it serves.

**Upgrading:** add `--model <provider>/<model>` to existing invocations, or
export `AUTODISCOVERY_MODEL`. The previous behaviour is
`--model vertex_ai/gemini-3.7-flash --embedding_model openai/text-embedding-3-large`.

### Changed: plot interpretation always happens outside the execution environment ([#74])

Every `--backend` now returns figures as structured outputs, and the CLI process
interprets them with `--vision_model`. Previously only `process` and `modal` did
that; `--backend local` instead had a generated matplotlib patch prepended to
each code block, which called the vision model from *inside* the executed
program and reported its token usage back as a marker line on stdout.

- Model credentials are no longer needed inside any execution environment, and
  `--vision_model` may name any provider on any backend — including
  `github_copilot`, which `local` previously could not use.
- The agent's code is no longer rewritten before execution.
- `local` figures now persist to `rich_outputs/` and appear in the HTML report,
  which they never did before.
- Image-analysis token usage is recorded through the usage tracker like every
  other call, under the `image_analysis` component (`image_analysis.local` and
  `image_analysis.modal` are gone).
- `asta-code-execution` returns matplotlib figures a cell left open, so a figure
  is captured whether or not the code called `plt.show()`.
- `asta-code-execution` no longer deadlocks when a cell run with
  `use_subprocess=True` returns more data than a pipe buffers — which any cell
  producing a figure does. `IPythonSession` now reads the child's result before
  waiting for the child to exit.

`--backend local` now runs each cell as an IPython cell in a child process using
the CLI's own Python environment, rather than as a script through AG2's
`LocalCommandLineCodeExecutor`. It remains the least isolated backend; `process`
(the default) is unchanged.

[#74]: https://github.com/allenai/asta-autodiscovery/issues/74

### Added: read-only data-library directories

`auto-discovery` accepts `--datalib_dir <path>`, repeatable: a directory the run
reads in place, alongside or instead of the datasets in `--dataset_metadata`.
A directory may hold any number of datasets in any layout; its `README.md`, if
present, describes it. The agents are shown each directory's README and a
bounded view of its file tree, the first experiment surveys it, and the manifest
is saved to `datalib_manifest.json` in the output directory. With
`--backend modal`, a directory under `/mnt/data` is mounted read-only in the
sandbox at the same path, from the `--bucket_path` bucket by the key its path
implies.

Without `--datalib_dir`, prompts and the first experiment are unchanged.

### Changed: the HTML report is the web UI's run view

The static report each run writes to `<out_dir>/report` is now built from the
web UI's own run view: the same experiment tree, table, top surprisals, details
panel, figures and session configuration, read-only and offline. The page is one
self-contained `index.html`, with the run's data in `data.js` and its figures in
`figures/` beside it.

The report is written when a run starts and rewritten as each experiment
finishes, and an open page picks up new findings by itself, so a long run's
results can be read while it is still going. `python -m autodiscovery.report <out_dir>` regenerates the
report for an existing run.

### Added: every run writes the static HTML report

`python -m autodiscovery.run` now writes `report/index.html` into the run's
results directory when it finishes, as `auto-discovery` already did. A run
leaves the same artifacts whichever way it is launched, including as a webapp
job. A report that cannot be generated is a warning; the run's results stand.

### Changed: clearer experiment section labels

Experiment sections in the web UI and standalone HTML report are now labeled
**Findings** (formerly Analysis) and **Validity Check** (formerly Review).

### Changed: deduplication defaults to `vertex_ai/gemini-3.8-flash`

The standalone `python -m autodiscovery.deduplication` helper retains its own
`--model` default, now `vertex_ai/gemini-3.8-flash` instead of
`vertex_ai/gemini-3.7-flash`. This is an exception to the main discovery CLI
model-selection requirement above; discovery runs pass their chosen model to
deduplication explicitly.

### Changed: Modal sandbox data is mounted at its store path

With `--backend modal`, the run's `users/<uid>/jobs/<jid>/data/` prefix is now
mounted in the sandbox at `/mnt/data/users/<uid>/jobs/<jid>/data` instead of
`/data` — the same path the job containers see it at. `DATASET_ROOT` and the
working directory follow it, so generated code that opens datasets by bare
filename is unaffected.

### Changed: code output is capped at 20,000 characters

The output of each executed code block is clipped to 20,000 characters,
keeping its beginning and end with a notice in between. Generated code that
printed a whole dataset previously grew every later model request by that
amount, and could exhaust the run's memory.

### Fixed: a failed data-loader step no longer spins forever ([#79])

If the data-loader experiment failed — e.g. a missing Vertex AI variable — the
root was re-selected forever with nothing left to run, writing the same log
lines at full speed. Exploration now stops after that failure.

[#79]: https://github.com/allenai/asta-autodiscovery/issues/79

## 1.0.1

### Breaking: Vertex AI is configured with litellm's own variables ([#78])

**`VERTEX_PROJECT_ID` and `VERTEX_LOCATION` are no longer read. Use
`VERTEXAI_PROJECT` and `VERTEXAI_LOCATION`, and set both.**

```sh
export VERTEXAI_PROJECT=your-gcp-project    # was VERTEX_PROJECT_ID
export VERTEXAI_LOCATION=global             # was VERTEX_LOCATION, was optional
```

litellm reads both variables itself, so this package no longer maps, defaults or
infers any Vertex setting — it only checks at startup that both are set, and
names the missing one in a one-line error. That check is the point of the
change: each of litellm's fallbacks silently produces a mid-run 404 that reads
as if the model does not exist. An unset project takes whatever project the
Application Default Credentials carry, and an unset location takes
`us-central1`, which does not serve `vertex_ai/gemini-3.7-flash`.

This fixes both 1.0.0 regressions in [#78] — an unset location no longer means
`us-central1`, and an unset project no longer means the credentials' project —
and it does so without a second set of names for the same two settings. The
rename is safe to make loudly: a deployment still setting only the old names
now fails at startup naming the new ones, rather than drifting onto a fallback.

litellm also accepts shorter `VERTEX_PROJECT` / `VERTEX_LOCATION` aliases, but
only in `embedding()` — every completion path reads the `VERTEXAI_` pair alone.
Set the `VERTEXAI_` pair; the startup check does not accept the aliases.

A model-flag mistake now exits with a one-line error instead of a traceback.
That covers the `<provider>/<model>` prefix error every 0.2.x command line hits
on upgrade.

[#78]: https://github.com/allenai/asta-autodiscovery/issues/78

## 1.0.0

First release of the litellm-based model layer ([#67], [#68]). Every model call
in the CLI now goes through [litellm](https://docs.litellm.ai/), which owns
provider routing, credentials, request shaping and wire formats. The
user-visible consequence is that **model flags now name their provider**, and
**Vertex AI authenticates through Application Default Credentials only**.

Upgrading requires editing your command line. Start with
**[Standalone CLI → Selecting models](docs/autodiscovery/standalone.md#selecting-models)**;
everything below is the summary.

### Breaking: model flags require a `<provider>/<model>` prefix

`--model`, `--belief_model`, `--vision_model` and `--embedding_model` now take
[litellm's](https://docs.litellm.ai/docs/providers) qualified naming, with
snake_case provider slugs. A bare model name is rejected at startup.

```sh
# 0.2.x
auto-discovery --model gemini-3.1-pro-preview ...

# 1.0.0
auto-discovery --model vertex_ai/gemini-3.7-flash ...
```

The prefix is required rather than inferred. A bare name is genuinely
ambiguous — `claude-haiku-4.5` is Anthropic direct or GitHub Copilot depending
on who you ask — and resolving one means asking litellm, which triggers
device-flow auth for some providers. An unqualified name fails immediately with
the qualified form to use:

```
'gemini-3.7-flash' is missing a provider. Model names are litellm-qualified
as <provider>/<model>, e.g. vertex_ai/gemini-3.7-flash or openai/gemini-3.7-flash.
```

`google/<model>` is also rejected. That was Vertex's OpenAI-compatible wire
prefix, never a litellm provider slug — use `vertex_ai/<model>`.

Any of litellm's ~149 providers may be named; there is no allow-list. The three
this project configures credentials for and tests are `vertex_ai`, `openai` and
`github_copilot`. Naming another means supplying its credentials yourself, per
litellm's env-var conventions.

Because the provider travels with each flag, one run can mix providers:

```sh
auto-discovery \
    --model github_copilot/claude-haiku-4.5 \
    --vision_model vertex_ai/gemini-3.7-flash \
    ...
```

### Breaking: Vertex AI requires Application Default Credentials

Raw bearer tokens are gone. `VERTEX_ACCESS_TOKEN`, `GOOGLE_OAUTH_ACCESS_TOKEN`
and `VERTEX_OPENAI_BASE_URL` are no longer read; litellm's `vertex_ai`
transport authenticates via `google.auth`. Use either a service-account key or
local user credentials:

```sh
export VERTEX_PROJECT_ID=your-gcp-project
export VERTEX_LOCATION=global                          # optional, defaults to global

export GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json  # service account
# ...or, for local development:
gcloud auth application-default login
```

`VERTEX_PROJECT_ID` and `VERTEX_LOCATION` keep working — they are mapped onto
litellm's `vertex_project` / `vertex_location` — so existing deployment config
needs no change beyond credentials. `OPENAI_API_KEY` is unchanged.

> Superseded: as of the next release these two names are no longer read. See
> [Vertex AI is configured with litellm's own variables](#breaking-vertex-ai-is-configured-with-litellms-own-variables-78) above.

### Breaking: default models changed

| Flag | 0.2.x default | 1.0.0 default |
| --- | --- | --- |
| `--model` | `gemini-3.1-pro-preview` | `vertex_ai/gemini-3.7-flash` |
| `--belief_model` | `gemini-3-flash-preview` | `vertex_ai/gemini-3.7-flash` |
| `--vision_model` | `gemini-3.1-pro-preview` | `vertex_ai/gemini-3.7-flash` |
| `--embedding_model` | (not a flag; hardcoded `text-embedding-3-large`) | `openai/text-embedding-3-large` |

Runs that relied on the defaults will now use Gemini 3.7 Flash ([#71]).
Expect different cost, latency and output than the 3.1 Pro preview default.

### Added: GitHub Copilot as a provider

Name it with the `github_copilot/` prefix; no extra install, litellm speaks it
natively. On an interactive terminal litellm runs GitHub's device-code login on
first use and caches the token itself. For non-interactive runs, pre-seed it:

```sh
export GITHUB_COPILOT_TOKEN_DIR=/path/to/dir   # default ~/.config/litellm/github_copilot
# the directory must contain a file named `access-token` holding a GitHub OAuth token
```

litellm does no TTY detection, so a headless run with no cached token prints a
device code and blocks for roughly three minutes before failing rather than
erroring immediately.

Copilot currently requires the `process` or `modal` execution backend — the
`local` backend's generated image-analysis code is tied to an OpenAI client.

### Added: `--embedding_model`, `--embedding_dimensions`, `--dedupe`

Deduplication embeddings were previously hardwired to OpenAI
`text-embedding-3-large` through a direct OpenAI client. They are now a normal
model flag, so dedupe can run on any litellm embedding provider:

```sh
auto-discovery --dedupe \
    --embedding_model github_copilot/text-embedding-3-small \
    --embedding_dimensions 1536 \
    ...
```

`--dedupe` was previously hardcoded off in the `auto-discovery` entry point and
is now selectable (`--dedupe` / `--no-dedupe`, default off).

Note that `text-embedding-3-small` at 1536 dimensions is not numerically
identical to the `text-embedding-3-large` default; keep the default when exact
embedding geometry matters.

### Added: model flags are validated before the first model call

Every flag is checked at startup against litellm's offline registry: the vision
model must accept image input, the embedding model must be an embedding model,
and chat flags must be chat models. A model litellm has not mapped yet is a
warning, not an error — providers ship models faster than litellm maps them.

For `github_copilot/` the check queries Copilot's own `/models` endpoint
instead, since litellm's static catalog is inaccurate in both directions for
Copilot: it lists models an account cannot call and omits ones it can. The live
list is read from litellm's cached API key and never triggers a login; with no
usable cached key, validation falls back to the registry with a warning
([#68]).

### Changed: per-model parameter handling

- `temperature` is dropped, with a warning, for models that reject it. This was
  a hardcoded `o4-mini` substring check; it now consults litellm's per-model
  reasoning support.
- `reasoning_effort=minimal` is mapped to `low` only for OpenAI models that
  litellm reports cannot take it, instead of for every non-Gemini model.
- Per-request sample caps (`n`) are applied per provider: 5 for `vertex_ai`, 8
  for `github_copilot`, 8 for OpenAI reasoning models. Requests above the cap
  are batched rather than failing.
- Parameters a model does not support are stripped by litellm
  (`drop_params`) rather than by hand at each call site.

Retry behavior is unchanged: this package's own truncated exponential backoff
still applies, configured by `LLM_RETRY_MAX_RETRIES`,
`LLM_RETRY_INITIAL_DELAY_SECONDS` and `LLM_RETRY_MAX_DELAY_SECONDS`. litellm's
own `num_retries` is pinned to 0 so there is one retry layer, not two nested
ones.

### Fixed

- Local dataset paths are resolved to their real file before symlinking into
  the work directory, and a broken existing symlink no longer silently wins
  over the resolved source.
- Directory datasets skip dotfiles at every level, not just the top.

### Packaging

- Added `litellm>=1.97.0,<2` and `google-auth`.
- Dropped `google-cloud-aiplatform` and the `ag2[openai,gemini]` extras
  (`ag2==0.10` is still required); provider SDKs are litellm's business now.
- `LICENSE` is bundled in each published distribution.

---

## Library-level changes

These affect code that imports these packages as a Python library. If you use
`asta-autodiscovery` only for the `auto-discovery` CLI, nothing below applies.

### Removed modules

- `autodiscovery.vertex_client` and `autodiscovery.vertex_config` — Vertex is
  reached through litellm, so there is no bespoke OpenAI-compatible client,
  base-URL builder or credentials refresher.
- `autodiscovery.log_utils` — dead since it was written.
- From `autodiscovery.utils`: `is_gemini_model`, `is_reasoning_model`,
  `normalize_vertex_model_name`, `max_n_for_model`, `normalize_reasoning_effort`,
  `get_vertex_access_token`, `get_openai_client_for_model`. Their replacements
  live in the new `autodiscovery.llm` module (`provider_of`, `model_info`,
  `accepts_temperature`, `max_n`, `normalize_reasoning_effort`, `validate`,
  `complete`, `embed`).
- `autodiscovery.agents.get_openai_config` is replaced by
  `get_llm_config`, and AG2 now talks to models through a `LiteLLMAG2Client`
  custom client rather than a patched `OpenAIWrapper`.

### Required and keyword-only model arguments

Functions no longer default to a model name, since no default can be
provider-correct. Model arguments are now required, and several are keyword-only:

- `run.run_mcts(...)` — `model_name`, `belief_model_name`, `vision_model` and
  `embedding_model` are required keyword arguments.
- `utils.query_llm(...)` — `model` is required; the `client` parameter is gone.
- `deduplication.dedupe(...)` — `model` and `embedding_model` are required
  keyword arguments.
- `deduplication.get_embedding(...)` — `model` is required; `client` is gone,
  replaced by an optional `dimensions`.
- `deduplication.get_llm_merge_decision(...)` — `model` is a required keyword
  argument.
- `agents.VisionHandler(vision_model=...)` — required.
- `run.save_nodes(...)` — takes `embedding_model` and `embedding_dimensions`.

Passing a bare model name to any of these raises
`autodiscovery.llm.ModelError`.

### `agent_usage_mode="per_response"`

No longer depends on monkey-patching AG2's `OpenAIWrapper`, so it can no longer
fail at startup with *"the patch could not be applied"*. The custom litellm
client records each response as it is produced.

[#67]: https://github.com/allenai/asta-autodiscovery/pull/67
[#68]: https://github.com/allenai/asta-autodiscovery/pull/68
[#71]: https://github.com/allenai/asta-autodiscovery/pull/71

## 0.2.2 and earlier

Not recorded here. See the
[commit history](https://github.com/allenai/asta-autodiscovery/commits/main).
