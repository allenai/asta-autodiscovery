# A dataset from documents, shared by runs

With `--input`, `auto-discovery` reads the documents that describe a dataset and builds what every
run on it is given: how the data were produced, in the documents' own words, without what the
documents found. The dataset is a folder of the workspace, built once and used by every run on it;
each run is a folder of its own.

```
WORKSPACE/
  data/<name>/     one dataset (below), built once and used by every run on it
  runs/<slug>/     one AutoDS run, its --out_dir: AutoDS's own files, experiments, intent, settings
```

```sh
auto-discovery --input the-garki-project.pdf --input ocr/ --input garki_model_fitting/ \
    --datalib_dir WORKSPACE/data/garki --model openai/gpt-6.2-sol --context_only
auto-discovery --datalib_dir WORKSPACE/data/garki --out_dir WORKSPACE/runs/reservoir-01 \
    --model openai/gpt-6.2-sol --intent @intent.md --n_experiments 20
```

The first command builds and checks the dataset `data/garki`, writes its part of the workspace page
(`data/garki/page.js`) and the workspace's page
(`WORKSPACE/index.html`, so the dataset can be reviewed before any run) and stops; a page that cannot
be written is a warning. The second runs on it. The
two can be one: the first command with `--out_dir`, `--intent` and `--n_experiments` instead of
`--context_only` builds the dataset, then runs on it.

`--datalib_dir` has two meanings. With `--input`, or when it names a dataset this command built
(its `.context/build.json` and `context/metadata.json` are there), it is the dataset folder, given
alone: built from `--input` if it is not built yet; used as it is, for nothing, if it was built the
same way from the same inputs; refused otherwise ("give the dataset a new name"), so that the runs on
it keep what they cite. A folder that is neither empty nor a dataset built here is refused too.

How a dataset was built is its identity, kept in `.context/identity.json`: the hash of its input
files, the context and audit models, a hash of each agent's effective prompt (the built-in one with
any `--prompt_dir` change), and a hash of the code that makes the dataset's files (`build.py`,
`team.py`, `ocr.py`; not `check.py`, which makes nothing and runs on every use, so a changed check
checks the datasets built before it again rather than refusing them). A build with any of these different is refused before anything is called or written, with
what differs: "built with a different audit model: anthropic/claude-sonnet-5-5 (now ...); prompts
changed: context_classifier". A dataset is never built again in place, since that would change what
older runs on it cite. A dataset built before identities were recorded is different to any build, and
refused the same way; a run with no `--input` can still use it (one in the older `snippets.json`
layout is checked by the check of then, `check_snippets.py`).

Several commands may start at once on one dataset, such as runs launched together, each with
`--input`. The build holds the dataset's lock, `.context/build.lock` (flock(2), so the operating
system releases it when its process ends, crashed or not; the process id in it is only for the
message of a command that waits). The first command builds; the others wait for the lock, then use
the finished dataset as it is, under the rules above. A command that waited for a build that did not
finish says so and stops with that build's exit code (4 at the spend cap), with its reason, which the
build leaves in `.context/failed.json`; one whose builder crashed says it ended without saying why.
It never builds in the failed build's place: the same command started again resumes the build from
its kept replies. A run with no `--input` holds the lock shared with other such runs while it checks
the dataset, so it waits only for a build under way.

A run writes nothing into the dataset: it is given copies of `context/` and `source/`, so code that
came with the data writes its `__pycache__` beside the copy it imports; the check writes
`.context/check.json` only when what it found changed, whole (so runs checking at once leave it as it
was); and a run's lock is shared and writes nothing.

Otherwise `--datalib_dir` keeps its plain meaning: a read-only data
library, repeatable, given to the run as it is.

A run on a dataset is given copies of its `context/` and `source/`, side by side alone in a temporary
directory, as two data library dirs, and the copy of `context/metadata.json` as its
dataset metadata; never `withheld/` or `.context/`. The copies are removed when the run ends. The run
records which dataset it used in its own `.context/dataset.json`: the dataset's name, its path from
the workspace (`data/garki`) and a hash of what a run is given, so its page can show that dataset
and refuse one that has changed since.

## Inputs

Each `--input` is a file or a directory. PDFs are the documents that describe the data and go to
`withheld/`, and so do their OCR records (`.json.gz`). Everything else is the data as delivered and
goes to `source/` as it is, byte for byte: a directory under its own name, its data and any code that
came with it side by side as the project shipped them (`source/garki_model_fitting/data/garki.db`
beside `source/garki_model_fitting/scripts/config.py`), and a file named directly at the top of
`source/`. In a directory, hidden files and directories, `__pycache__` and `node_modules` are not
read, and a file reached twice counts once. The data files in `source/` (`.db`, `.sqlite`,
`.sqlite3`, `.csv`, `.tsv`) are the datasets `metadata.json` names.

With a dataset folder, the data come only through `--input`: dataset paths as well are a flag error,
and so are `--dataset_metadata`, `--description` and `--dataset_description` (the dataset writes its
metadata and description) and `--backend modal`, which cannot reach the dataset on this machine. At
least one PDF and one data file are needed. Without `--input` or a dataset, dataset paths work as
they always have.

Each PDF is read from its OCR record ([s2p2](https://github.com/allenai/s2p2) `--component ocr`),
matched by the PDF's SHA-1. A `.json.gz` in a directory that is not a readable record is skipped
with a note; one named directly is an error. A PDF with no record among the inputs is read by
`--ocr_command` (default `$AUTODISCOVERY_OCR_COMMAND`), if one is given: it is called as
`COMMAND PDF PATH` and writes the record to `PATH`, a temporary file, which is checked to be that
PDF's record and then kept as `withheld/<sha1>.json.gz`.

Code that came with the data stays where the project put it, so it finds its data the way it was
written to, with no settings and no edits: Garki's `scripts/config.py` finds `../data/garki.db`.
AutoDiscovery gives the agents each data library dir at its own path (locally, the path it was given;
in a job, mounted under its folder name), and the copies are real files, not links, so code that
resolves its own path (`Path(__file__).resolve()`) stays among them and cannot reach the dataset's
`withheld/` or the workspace. AutoDiscovery holds nothing specific to a dataset: `context/README.md`
says only, generically, that `source/` is the data as delivered, read-only, that any code in it came
with the data and is optional (its choices are the project's, not facts about the data), and that
files are to be named by paths relative to the data library, never by the run's working directory.

## Flags

| Flag | What it does |
| --- | --- |
| `--input PATH` | A document, an OCR record, or the data as delivered, a file or a directory. Repeatable. Needs the dataset folder as the one `--datalib_dir`. |
| `--datalib_dir DIR` | With `--input`, or naming a built dataset: the dataset folder, `WORKSPACE/data/<name>`. Otherwise a plain data library. |
| `--context_only` | Build the dataset (or check the built one) and stop. `--out_dir` and `--n_experiments` are then not needed. |
| `--context_model` | The model the writer and the classifier use (default: `--model`). |
| `--context_audit_model` | The model of the final audit, which must be of another provider than `--context_model` (default: `anthropic/claude-sonnet-5-5`, or `openai/gpt-6.2-sol` when `--context_model` is an Anthropic model). |
| `--context_max_usd` | What bounds the review, and everything else spent on the dataset: stop before a model call once this much is spent on it, over every build of it (default 5). `0` only replays kept replies. |
| `--max_revisions`, `--experiment_max_usd` | The run's, not the build's: an experiment is revised at most this many times (default 3) and while it has spent less than this (default $4.50), whichever ends first ([hypothesis generation](hypothesis_generation.md)). |
| `--prompt_dir` | Changes to the agents' prompts, as for the experiment agents (see below). |
| `--ocr_command` | OCR for a PDF with no record among the inputs. |

Exit codes: 3 when the check fails, 4 at the spend cap, 2 for most flag errors, and 1 for any other
stop, each with a message.

## What is written

```
WORKSPACE/data/<name>/     context/ and source/ are what a run is given (it runs on copies);
                           withheld/ and .context/ never are
  context/
    metadata.json          the run's dataset metadata: each data file as AutoDS's own builder writes
                           it when given data files without --input (its path from here,
                           ../source/garki_model_fitting/data/garki.db; an empty description; for a
                           .csv or .tsv its column names), and the description every agent reads (below)
    evidence.json          the passages of the documents, as the theorizer's TheoryStore (below), each
                           record one OCR block word for word under its uuid (E12), except that each
                           sentence that states a result is replaced by [removed: result statement]
                           (a run of them by one mark)
    README.md              what is here and beside it, how to cite, and to name files by paths
                           relative to the data library
  source/                  the data as delivered, byte for byte, in the layout it came in
  withheld/                what agents never get, and nothing else:
    <the PDFs>
    <sha1>.json.gz         each PDF's s2p2 OCR record, as it came in or was made
    evidence.json          the same records verbatim, with where each is
    papers.json            each document's title and OCR text by page
    results.json           every sentence removed from a record, with the reason
  .context/                llm/ (every model reply, and spend.json), build.json, check.json,
                           inputs.json (each input file's sha256, by where it went, and one hash over
                           them all) and identity.json (how the dataset was built, above)
WORKSPACE/runs/<slug>/     the run: AutoDS's own files (args.json, mcts_node_*.json, report/, ...),
                           and .context/dataset.json (which dataset it used)
```

There is no `context.md`: the description is `metadata.json`'s, which AutoDS reads anyway. Every file
the build writes for the documents is a type of the theorizer's, from `asta_schema.theorizer`; there is
no schema of the build's own.

### The description

`metadata.json`'s `description`, which every agent reads before every analysis, is the writer's summary
in three sections (each sentence citing the records it rests on, `[E12]`), how to cite, and then
**All snippets**: every record of `context/evidence.json`, by topic and then id, each as `[E12] <its
masked text>` (a table on the lines after its id, as Markdown), a blank line apart. That section is
written by code from the records, never by a model, so it cannot drop or alter one; the check confirms
it holds exactly the records, each once, as masked. Its size is the context's cost in every prompt:
the build prints it, in characters and about 4 characters a token, and keeps it in `build.json` under
`summary.description_size` (the Garki report's is about 42,000 tokens).

### `context/evidence.json` and `withheld/evidence.json`

Each is a theorizer `TheoryStore` with no theories: one `ExtractionSchema` (`extraction-schema-1`) and
one `ExtractionResult` per source document (`extraction-result-1`, ... in the documents' name order),
whose `paper_id` is the document's file name (`the-garki-project.pdf`) and whose `extracted_data` are
its records, in id order. A record's `uuid` is its id, `E12`; it is in both files under the same uuid.
Slots (`ExtractedValue` holds nothing nested):

| Slot | context/ | withheld/ |
| --- | --- | --- |
| `text` | the OCR block (a table as Markdown), each run of removed sentences as one `[removed: result statement]`; a record that was only results is the mark alone | the block's text, verbatim |
| `kind` | `body` or `table` | the same |
| `topic` | one of the topics below | the same |
| `page` | its page, from 1 | the same |
| `section` | the heading above it, or `null`; a heading that states a result is left out (null) | the heading, verbatim |
| `char_start`, `char_end` | | where `text` is in its paper's `paper_markdown` |
| `ocr_block` | | `<document number>-<page>-<the recogniser's block number>`, `1-48-7` |
| `boxes` | | `["x0 y0 x1 y1"]`, the block's box as fractions of the page from the top left |

### `withheld/papers.json`

A theorizer `PaperStoreFile`: `paperstore` has one `Paper` per source PDF under its file name, with
`status` `full-text`, `title` as OCR read it, and `paper_markdown`, the OCR text by page: `## page N`,
then the page's blocks (page furniture left out) a blank line apart. `paperstore_lut` maps each title to
its key. No S2 ids: the build looks nothing up.

### `withheld/results.json`

A list of theorizer `EvidenceRef`s, one per sentence removed from a record, in record order and then
sentence order:

| Key | What it is |
| --- | --- |
| `text` | the reason this sentence reports a result, in the classifier's or auditor's own words, naming the result |
| `uuids` | `["E12"]`, the record it came from |
| `id` | its own id, `R1`, `R2`, ... |
| `sentence` | the sentence (a table: the row), exactly as in the record's verbatim text |
| `stage` | which removed it: `classifier pass N` or `audit round N` |
| `marker` | which `[removed: result statement]` in the record's masked text it replaced, from 0; sentences side by side share one |
| `char_start`, `char_end` | where it is in the record's verbatim `text` |

## How the context is built

Three agents read the documents. They are AG2 agents on the same model client as the experiment
agents, and each answers in a fixed structured shape. None writes a snippet: code cuts every OCR
block into sentences, shown as `<1> ...`, `<2> ...` (a table into rows), and the agents only name
blocks and sentences by number. A list number or an abbreviation such as "Fig." or "et al." does not
end a sentence.

1. **The writer** picks OCR blocks by ID and files each under a topic. A heading is never a
   record; a block picked twice is one record. Each pick is a record, E1..En, in topic order
   then document order.
2. **The classifier** reads each snippet alone, with its page and the heading above it, as
   numbered sentences with those already removed shown as `[removed: result statement]`, and names
   the sentences that state or imply a result, each with its reason: the specific result it reports
   (what quantity, comparison, trend or conclusion, of whom), never only "states a result". Each is
   replaced by the mark; the rest of the snippet stays. A snippet with no text left is not read again
   (its record is the mark alone). The classifier also reads each heading shown above a record alone,
   pass after pass until a pass flags none, and a heading that states a result is left out of
   `context/`. It then reads every
   snippet with text left again, a fresh reply each pass (the pass is part of what a kept reply is
   keyed by), until a whole pass names none. There is no round setting: only `--context_max_usd`
   bounds the passes, and a build stopped at the cap is never taken for a clean pass (below).
3. **The writer** writes the description from the snippets, as masked (all but those on how the
   data have been analysed), each sentence citing the snippets it rests on by id, `[E12]`. Its
   three headings are fixed by code: a further section from the model is dropped, and a missing one
   is left empty. A sentence that cites anything not in `context/`, or cites nothing, is dropped. The classifier then reads each
   remaining sentence alone and says whether it states a result, pass after pass until a pass
   flags none, and each sentence it flags is dropped; `build.json` lists them, under
   `summary.description.removed`.
4. **The auditor**, a model of another provider (`--context_audit_model`), reads what agents are
   given as written: the description in `metadata.json`, which holds every record as masked under
   All snippets, and the headings `evidence.json` shows, in parts of at most 30,000 characters (cut
   between paragraphs), every part, and quotes every sentence or heading that states or implies a
   result, with its reason, as specific as the classifier's. Each quote is looked for, word for word and piece by piece around marks, among every
   sentence still shown, and removed wherever it is: a snippet sentence the same way (stage `audit
   round N`), a description sentence dropped, a heading left out. A quote found nowhere word for word is matched to the
   closest sentence, if close, of the snippet it names. A description sentence whose snippets the
   audit has emptied is dropped too. Then it reads everything again, until a reading quotes nothing
   new. A quote that cannot be found in what it read fails the build: nothing of that reading is
   removed, the check fails (exit code 3) and no experiment runs. Its rounds, the
   quotes it could not find, and a hash of each file its last reading read go in `build.json`.

A result is defined in the prompts as a finding: an estimate of a population characteristic, an
association, comparison, trend or effect, a conclusion, a tested hypothesis, or a method justified
by a finding. They say plainly what is not one: the study's design and conduct (areas, clusters and
how they were chosen, phases and dates, the interventions with their doses and schedules, sampling,
survey schedules, procedures, the choice of a method, material or site, counts of what was
collected), the data's quality and limits, and a figure or table caption that only says what it
shows. When unsure whether a sentence reports a finding, the agents remove it; that is for findings
only, never a reason to remove design text.

The prompts of the classifier and the auditor reuse the definition of a result and the audit of an
earlier card build, whose findings filter and findings audit reached no readable result on the
Garki report.

A reply not in the shape asked for is asked for once more; a second such reply stops the build with
an error. Every reply is kept under the dataset's `.context/llm`, keyed by agent, system prompt,
model, prompt and, for the classifier, the pass, so the same command again resumes a build that
stopped at the spend cap (exit code 4) for nothing. (A dataset built to the end is not built again
from the same inputs: it is used as it is.) What has been spent there is kept in
`.context/llm/spend.json`, and `--context_max_usd` caps that total, over the picks, every pass
of the classifier, the headings, the description and the audit, so resuming needs a cap above what is already
spent. At the cap the build stops before the next call with a message, and writes no `build.json`:
nothing runs on it. Up to 8 calls run at once, and those under way when the cap is
reached finish, so spend can pass the cap by what they cost. A model with no known price cannot be
capped; the build warns once. The cost line printed at the end gives this build's spend, the total
for the dataset, and the spend of each stage (`context_writer`, `classifier (snippets)`,
`classifier (headings)`, `classifier (description)`, `auditor`), which `build.json` also keeps under
`cost.stages`; then each model's calls, prompt tokens, how many of them were read from the provider's
prompt cache, completion tokens, and dollars at litellm's input, cache-read and output rates, which
`build.json` keeps under `cost.by_model` (with `usd_reported`, litellm's own cost of each response,
which the cap counts).

A build resumed after the spend cap copies only the files that changed and removes only those no
longer given; `source/` and `withheld/` are not cleared first.

Nothing is computed from the data: a data-profiling step (sizes, grouping levels, repeats, what
the data's own codebook describes) may return later as its own stage, before the snippet filter.

## Configuring the agents

The agents take prompt changes from `--prompt_dir`, the same directory as the experiment agents:
`context_writer.md`, `context_classifier.md` and `context_auditor.md` are added to the end of that
agent's built-in prompt; `<agent>.replace.md` is used instead of it.

The built-in prompts define a result: an estimate of a population characteristic, an association,
comparison, trend or effect, a conclusion, a tested hypothesis, or a method justified by a finding.
Statements about how the data were produced, coded and checked, and about their quality and limits,
are not results. Adding to the classifier's prompt is the way to have it remove more, for example
a kind of statement a field treats as a finding.

A changed prompt is a new cache key, so that agent's replies are paid for again. What it answers
also changes what the later steps are asked: a change to the writer's prompt changes the picks, and
so what the classifier and the auditor read.

## The check

Every build ends with a check that shares no code with it (`autodiscovery/context/check.py`; run
alone as `python -m autodiscovery.context.check WORKSPACE/data/<name>`), and so does every use of a
built dataset. It reads the files and the raw OCR records, writes what it found to the dataset's
`.context/check.json`, and fails with exit code 3, before any run, unless:

- **types**: `metadata.json` has the fields AutoDS reads; both `evidence.json` files are `TheoryStore`s
  of one schema, no theories, and records with the schema's slots of their types; `papers.json` is a
  `PaperStoreFile`; `results.json` a list of `EvidenceRef`s with the keys above. This needs no
  dependency; when asta-schema is installed, each also validates as its asta-schema type
  (`DatasetMetadata`, `TheoryStore`, `PaperStoreFile`, `EvidenceRef`). The other checks run only once
  this one passes;
- **evidence**: every record is in both evidence files, once, with the same uuid, document, kind,
  topic and page; its verbatim text is its OCR block word for word, on the block's page, at its
  `char_start` and `char_end` in its paper's text, with a box inside the page; its masked text is the
  verbatim text with exactly the `results.json` sentences of that record masked (side by side, as one
  mark), and each names the mark it became; its heading in `context/` is its own or none;
- **withheld**: each sentence of `results.json` is at its offsets in its record's verbatim text, names
  a record, and is nowhere in `context/` (one of 25 characters or fewer need only be gone from its
  record); no sentence dropped from the description and no heading left out is in `context/`, nor is
  a document's title, as OCR read it, unless it is 30 characters or fewer (a project's name);
- **audit**: the auditor's last reading was of `evidence.json` and `metadata.json` as they are now
  (by their hashes) and removed nothing, and it found every passage it quoted;
- **citations**: each sentence of the description's summary cites records by id, `[E12]` or
  `[E3, E25]`, each a record of `context/evidence.json` with text left; All snippets holds exactly
  the records of `context/evidence.json`, each once, as masked;
- **files**: each dataset in `metadata.json` is a file in `source/`; the dataset holds only
  `context/`, `source/`, `withheld/` and `.context/` (and `page.js`, its part of the workspace page); `context/` only `README.md`, `metadata.json`
  and `evidence.json`; `source/` is what came in, byte for byte (the files and hashes
  `.context/inputs.json` lists for it), with no PDF or OCR record; `context/` and `source/` hold no
  link and no copy of a file in `withheld/`, so nothing in `withheld/` is reachable from what a run
  is given; and `withheld/` only the PDFs, their OCR records, `evidence.json`, `papers.json` and
  `results.json`.

## The page

A workspace has one page, `WORKSPACE/index.html`: every dataset under `data/` once, each PDF carried once, and
every run under `runs/`. It is a shell (the page's code, styles, fonts and libraries, no data) and each writer
owns a data file of its own, so runs going on at once never write the same file:

| File | Holds | Written |
| --- | --- | --- |
| `index.html` | the shell, stamped with a version of its code | when missing or its code has changed |
| `data/<name>/page.js` | the dataset's files, the PDFs among them, its cards and reader's data | when the dataset is built (`page.write_dataset`), or when missing; never during a run |
| `runs/<slug>/page.js` | the run's experiments as files, what they cite, its status and cost | by that run only: when it starts, after an experiment at most once a minute, when it ends (`python -m autodiscovery.report OUT` too) |
| `runs/index.js` | every run's entry and every dataset's file paths | by whichever writer comes last, from a scan of `runs/` and `data/` |

Each file is written whole and then renamed into place, so nothing reads one half written. The shell loads
`runs/index.js` first and a run's or a dataset's file as a `<script>` when it is first in view, so the page still
opens from disk. While a run in it is going on, the page reads `runs/index.js` again every 30 seconds, and the
file of a run that has changed: the runs list, the tree and that run's graph show its experiments as they come.
`python -m autodiscovery.context.page WORKSPACE` writes it all. The page is drawn in the viewer's own styles (its colours, type, buttons and motion, read from the built
viewer). Its bar holds only AutoDiscovery's logo, which goes to
`runs`. Everything else is a tree of files:

```
data/
  <name>/                 a dataset: built once and shared by the runs on it
    context/              metadata.json (opens on its description: Context | JSON), evidence.json (JSON | By
                          topic), README.md
    source/               the data as delivered: a table's first rows, code highlighted
    withheld/             results.json, evidence.json, papers.json, the PDFs (in the reader); the OCR records stay
                          on disk, not on the page
    usage.json            what building it cost: its .context/build.json's record of cost
runs/                     the view the page opens on: every run, its dataset and its cost
  <slug>/                 a run; choosing it shows its graph
    experiments/          the graph (AutoDiscovery's own viewer, in its embed mode); an experiment's folder
      1/ ...              opens its panel in the graph's one panel slot
    intent.md  settings.json  llm_usage_summary.json (what its models cost, as the run records it)
```

Every run's folders are in the tree from the start; a run holds no data of its own. A run whose dataset has
changed since it used it (the hash in its `.context/dataset.json`) is listed in `runs` and not shown. The page of
each run and the runs index of the layout before are removed when a run writes (only files this tool wrote).

What depends on a run or a dataset follows the route. `#/runs/<slug>/...` is that run and its dataset;
`#/data/<name>/...` is that dataset, read with the run last in view if it used it, else the latest run on it; a
card's Experiments row names the run. The
cards (E12 is a dataset's), the pink rule, the editor's colours, the graph (a frame per run) and the PDF reader (a
frame per dataset) are each keyed by run or dataset and change with the route.

The page reads what the build writes: the description in `metadata.json`, `context/evidence.json` (each record a
passage: its `uuid`, its text as the agents read it, its topic and page), `withheld/evidence.json` (the same
records verbatim, with their boxes on the page, which place the reader's marks), `withheld/papers.json` (each
document's title) and `withheld/results.json` (each removed sentence: the model's reason, which is the card's
its Why row, its stage, the record it came from and its mark). An older dataset's `snippets.json`, snippet file per
topic, `results.md` and `context.md` are still read. A citation is shown short, `[E128]`, whatever file it names in
the text; its card gives the item's file as a path that opens it, on one line, its end kept, the whole path in its
native tooltip.

Where the build lists every passage after the writer's summary ("All snippets"), the Context view shows the
summary, then the list by topic: a section to each topic that closes, each passage's `[E12]` live (colour, card,
flash) and its removed sentences' marks opening as elsewhere. A bar at the top jumps to the summary and to each
topic, and the list's head jumps back. "Cited by N sentences" and green count the summary's sentences only, not a
passage's own line in the list; "Find in snippets" on an uncited passage goes to its line there.

The graph is the viewer's embed mode (`report/graph.html?embed=1`; `ui/src/report/ReportPage.tsx`): the
experiments list opens at half the width with an X to hide it and an "N experiments" button to bring it back,
an experiment chosen takes the list's place at its width, the panel's edge is dragged (or moved with the arrow
keys), the graph recentres in what is left, and the chosen experiment is posted to, and taken from, the page.
The page adds only `links.js` to the viewer's copy.

Text opens in an editor, code in the viewer's own code colours. Python is coloured by a small grammar of the
page's own (`context/python-tokens.json`): Monaco's loses its place at an f-string's `{...}`. A citation is pink if the run in view's
experiments cite it, green if the description's summary does and grey otherwise: underlined, never filled.
Hovering shows its card, the same card in the editor, the graph and the PDF reader; a table passage is drawn as a
table and OCR's `$math$` as text. A card is anchored to its citation: it scrolls with the text and closes once the
citation leaves the view. A click opens the citation, and from there a second click opens its place in the PDF,
where the quote is outlined. What a link was followed to flashes once in the viewer's pink and settles (with
reduced motion it does not flash). A passage withheld from the run has a card that says so and why, and a dashed
outline in the reader. Where a passage shows `removed: result statement`, the mark, wherever it is shown, is a button that opens the
removed sentence's own card, as any citation's: its R id, its path, the sentence quoted, and a Why row with the
model's reason and the stage that flagged it; in the reader it is also outlined on its page. Escape gives the mark
back (the page is for people; nothing of it is written to `context/`). A Markdown file opens as source; the switch at its top right,
Markdown | Preview (the reader's own PDF | Markdown control), shows it rendered, with its citations live. A card's
"Cited by N sentences", or its experiments, opens that place when there is one; when there are more it opens the
editor's own list of references (what Shift+F12 opens), holding only the summary's sentences or only the
experiments' files.

In the reader every passage is underlined in its colour, placed by its boxes and, inside them, by the PDF's text
layer line by line. A click on a mark (a removed sentence's too) makes it the open one: the outline and its ID
move to it and it flashes. A card about a mark sits beside the mark's lines, in the page's margin where there is
room and else under or over them, never over the lines being read; it scrolls with the page and closes once the
mark leaves the view.

Every open is a link (`#/data/garki/context/evidence.json?cite=E12`, `#/runs/<slug>/experiments?exp=3`), so Back
and Forward move through them; links from before (`#/graph`, `#/context/...`, `#/withheld/...`, a run's `data/`,
`snippets.json`, `context.md`, `results.md`, `?id=`) go where their file is now, read against the run the page was
written for. On a narrow screen the tree is a drawer behind a Files button, and the graph is the viewer's own
narrow view: its run panel, an experiment as a full sheet. On a wide one the experiment's panel takes two thirds
of the view and a handle on its free edge sizes it (drag, or arrow keys; the width is kept); a round button at the
graph's top left shows and hides the viewer's own list of every experiment; and the tree's edge is dragged like an
editor's sidebar (180px to half the window, kept; a double click puts it back).

From the keyboard: arrows, Home and End move in the tree and Enter opens; Left and Right move
along the tabs, Delete closes one and Enter keeps a preview tab and goes into its view. In the
editor, on a citation, Enter (or F12) opens it, Ctrl+K Ctrl+I (Cmd on a Mac) shows its card with
the keyboard in it, Escape gives the editor back, and Shift+F12 lists where it is cited. In the
PDF reader each quote is a button: Enter shows its card. Citations in the graph's experiment panel
answer only to the pointer; the same text is in the experiment's files.

The `runs` view lists each run with its name, status, experiments, dataset and cost: dollars, and the share of its
prompt tokens read from a cache, "—" where the run's record has neither (an older run). The breakdown is the run's
own `llm_usage_summary.json`, and a dataset's `usage.json` its build's record of cost, each in the editor.

The page holds the text and PDFs it shows, its own script and style, and the viewer's fonts (its
two Manrope `@font-face` rules, copied from the built viewer; where no viewer is built the font is
linked instead). Monaco and pdf.js are fetched once from npm into `~/.cache/autodiscovery/page-libs`,
each checked against a pinned sha256, and copied to `lib/` beside the page, so the page needs no network.
A fetch times out after 15 seconds, and one that failed is not tried again by the same process. Where they
cannot be fetched, the page links them from cdnjs instead, and without a network shows text plain.

### An older run

A run outside a workspace (its context in itself: `OUT/context` and `OUT/withheld`, or `OUT/data/...`) keeps a
page of its own, `OUT/index.html`, the same page over one run and its data, written when the run starts, when it
ends and at most once a minute between. AutoDiscovery recorded no hash of what such a run was given: the first
page written after it records the sha256 of every file of its context in `OUT/.context/given.json`, and the page
is not written again once the context differs from that record (a warning during a run). Its page also writes
`index.html` in the directory above `OUT`, which opens the page written last on its `runs` view; the other runs
there are folders that open their own pages. Neither is written over a file `auto-discovery` did not write.
