"""A dataset built from the documents that describe its data (``auto-discovery --input ...``), and runs on it.

    auto-discovery --input the-garki-project.pdf --input garki_model_fitting/ \
        --datalib_dir WORKSPACE/data/garki --out_dir WORKSPACE/runs/reservoir-01 --intent ...
    auto-discovery --datalib_dir WORKSPACE/data/garki --out_dir WORKSPACE/runs/reservoir-02 --intent ...

Each ``--input`` is a file or a directory: PDFs are the documents and ``.json.gz`` files their OCR records,
which go to withheld/; everything else is the data as delivered, copied into source/ as it is (a directory under
its own name, its data and code side by side as the project shipped them). With ``--input``, data come only
this way.

The dataset is a folder, ``WORKSPACE/data/<name>``, named by the one ``--datalib_dir``, built once and used by
every run on it (build.py): ``context/`` (the dataset metadata with the description every agent reads, and
passages of the documents with every sentence that states a result removed), ``source/`` (the data as
delivered), ``withheld/`` (what agents never get) and ``.context/`` (the build's state: every model reply,
the spend, build.json, check.json and the inputs' hashes). A run is given copies of context/ and source/, side
by side alone in a temporary directory, one data library dir each, and records which dataset it used in its
own ``.context/dataset.json``. The build is checked by code that shares nothing with it (check.py).

Built again from the same inputs, a dataset is used as it is; from other inputs, it is refused, so the
citations of runs on it never break. Every model reply is kept under ``.context/llm``, so a build that stopped
at the spend cap resumes for nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys

OCR_COMMAND_ENV = "AUTODISCOVERY_OCR_COMMAND"
DATA = (".db", ".sqlite", ".sqlite3", ".csv", ".tsv")  # the files metadata.json names as datasets
SKIP_DIRS = ("__pycache__", "node_modules")
# the folders of a dataset a run is given, each as a data library dir of that name, side by side
GIVEN = ("context", "source")


def sort_inputs(paths: list[str]) -> dict:
    """The input files: ``documents`` (PDFs) and ``ocr`` (their OCR records), each a list of paths, which go to
    withheld/; ``source``, every other file, by its path, mapped to where it goes in source/: the data as
    delivered; and ``data``, the paths in source/ of the data files (.db, .sqlite, .sqlite3, .csv, .tsv).

    A directory is copied into source/ as it is, under its own name, data and code side by side as the project
    shipped them (``garki_model_fitting/data/garki.db``, ``garki_model_fitting/scripts/config.py``), but for
    hidden files and directories, ``__pycache__``, ``node_modules``, and its PDFs and OCR records, which go to
    withheld/. A file named directly goes to source/ at the top. An OCR record that cannot be read is an error
    when named and skipped when it only sits in a named directory. A file reached twice counts once.
    """
    from autodiscovery.context import ocr

    found: dict = {"documents": [], "ocr": [], "source": {}, "data": []}
    seen: set[str] = set()
    for given in paths:
        given = os.path.abspath(given)
        if not os.path.exists(given):
            raise SystemExit(f"auto-discovery: no such input: {given}")
        files = [given]
        if os.path.isdir(given):
            files = []
            for root, dirs, names in os.walk(given):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
                files += [os.path.join(root, n) for n in names if not n.startswith(".")]
            files.sort()
        for path in files:
            if os.path.realpath(path) in seen:
                continue
            seen.add(os.path.realpath(path))
            lower = path.lower()
            if lower.endswith(".pdf"):
                found["documents"].append(path)
            elif lower.endswith(".json.gz"):
                try:
                    ocr.record_sha1(path)
                except ValueError as e:
                    if path == given:
                        raise SystemExit(f"auto-discovery: {e}") from e
                    print(f"auto-discovery: skipped {e}", file=sys.stderr)
                    continue
                found["ocr"].append(path)
            else:
                rel = (
                    os.path.join(os.path.basename(given), os.path.relpath(path, given))
                    if path != given
                    else os.path.basename(path)
                )
                found["source"][path] = rel
    dests = list(found["source"].values())
    twice = sorted({d for d in dests if dests.count(d) > 1})
    if twice:
        raise SystemExit(f"auto-discovery: two inputs would be source/{twice[0]}")
    names = [os.path.basename(p) for p in found["documents"]]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise SystemExit(f"auto-discovery: two documents are named {twice[0]}")
    found["data"] = sorted(d for d in dests if d.lower().endswith(DATA))
    return found


def ocr_records(
    dataset: str, pdfs: list[str], given: list[str], command: str | None
) -> dict[str, str]:
    """PDF -> its OCR record, kept beside it in the dataset at withheld/<sha1>.json.gz.

    A record is one given as an input, matched by the PDF's SHA-1, else made by the OCR command, which
    writes beside it and is moved into place once it is the PDF's record.
    """
    from autodiscovery.context import build, ocr

    kept = os.path.join(dataset, "withheld")
    os.makedirs(kept, exist_ok=True)
    try:
        have = ocr.find_records([kept, *given])
    except ValueError as e:
        raise SystemExit(f"auto-discovery: {e}") from e
    records = {}
    for pdf in pdfs:
        sha1 = build.sha(pdf, "sha1")
        dest = os.path.join(kept, sha1 + ".json.gz")
        if sha1 in have:
            build.copy(have[sha1], dest)
        elif command:
            part = os.path.join(kept, f"{sha1}.partial.gz")
            try:
                subprocess.run([*shlex.split(command), pdf, part], check=True)
                if ocr.record_sha1(part) != sha1:
                    raise ValueError(f"{part} is the OCR record of another PDF")
                os.replace(part, dest)
            except FileNotFoundError as e:
                raise SystemExit(f"auto-discovery: the OCR command was not found: {e}") from e
            except subprocess.CalledProcessError as e:
                raise SystemExit(
                    f"auto-discovery: the OCR command failed on {pdf} (exit code {e.returncode})"
                ) from e
            except ValueError as e:
                raise SystemExit(
                    f"auto-discovery: the OCR command gave no record of {pdf}: {e}"
                ) from e
            finally:
                if os.path.exists(part):
                    os.remove(part)
        else:
            raise SystemExit(
                f"auto-discovery: {pdf} has no OCR record (sha1 {sha1}): give one as an "
                "--input (*.json.gz), or an OCR command with --ocr_command"
            )
        records[pdf] = dest
    return records


def add_arguments(target: argparse._ActionsContainer) -> None:
    """Add the flags that build a run's context from documents."""
    target.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "A document that describes the data, or the data as delivered. A file or a directory: PDFs "
            "(the documents) and their OCR records (.json.gz) go to withheld/; everything else is copied "
            "into source/ as it is, a directory under its own name with its data and code side by side. "
            "Repeatable. Needs at least one PDF and one data file, and the dataset folder to "
            "build as the one --datalib_dir (WORKSPACE/data/<name>); the dataset's description is written "
            "from the documents, with what they found left out. With --input, data come only this way."
        ),
    )
    target.add_argument(
        "--context_only",
        action="store_true",
        help=(
            "Build the dataset from --input (or check the built dataset given as --datalib_dir), then stop "
            "before any experiment; --out_dir and --n_experiments are then not needed"
        ),
    )
    target.add_argument(
        "--context_model",
        default=None,
        help=(
            "Model for the agents that pick the passages, write the description and judge each passage for "
            "results, as litellm's <provider>/<model> (default: --model)"
        ),
    )
    target.add_argument(
        "--context_audit_model",
        default=None,
        help=(
            "Model for the final audit of the context, which must be of another provider than "
            "--context_model; anything it finds fails the build (default: anthropic/claude-sonnet-5-5, or "
            "openai/gpt-6.2-sol when --context_model is an Anthropic model)"
        ),
    )
    target.add_argument(
        "--context_max_usd",
        type=float,
        default=5.0,
        help=(
            "What bounds the context's review, and everything else spent on it: the build stops before a "
            "model call once this much has been spent on the context in --out_dir, over every build there "
            "(picking the passages, judging each for results pass after pass until a pass finds none, the "
            "description and the final audit). A stop is never a pass: nothing runs, and the same command "
            "with a higher cap resumes from the kept replies. Up to 8 calls run at once and those under way "
            "finish, so the spend can pass the cap by what they cost. 0 only replays kept replies (default: 5)"
        ),
    )
    target.add_argument(
        "--ocr_command",
        default=os.environ.get(OCR_COMMAND_ENV),
        metavar="COMMAND",
        help=(
            "OCR for a PDF with no record among the inputs, called as COMMAND PDF PATH; it writes the "
            "PDF's s2p2 OCR record (gzipped JSON) to PATH, a temporary file, which is checked and kept "
            f"in the dataset as withheld/<sha1>.json.gz. Defaults to ${OCR_COMMAND_ENV}."
        ),
    )


def resolve_models(args: argparse.Namespace) -> None:
    """Set the context's two models, ``args.context_model`` (default: ``--model``) and
    ``args.context_audit_model`` (default: one of another provider), and check them as the run's model flags
    are checked. Raises ModelError when either cannot be used or both are of one provider.
    """
    from autodiscovery import llm
    from autodiscovery.context.team import default_audit_model

    args.context_model = args.context_model or args.model
    llm.validate(args.context_model, flag="--context_model")
    args.context_audit_model = args.context_audit_model or default_audit_model(args.context_model)
    llm.validate(args.context_audit_model, flag="--context_audit_model")
    if llm.provider_of(args.context_audit_model) == llm.provider_of(args.context_model):
        raise llm.ModelError(
            f"--context_audit_model ({args.context_audit_model}) must be of another provider than the model "
            f"that judges the passages ({args.context_model}), so that the audit does not share its blind spots"
        )


def is_dataset(path: str) -> bool:
    """Whether `path` is a dataset this command built (its .context/build.json and context/metadata.json)."""
    return os.path.isfile(os.path.join(path, ".context", "build.json")) and os.path.isfile(
        os.path.join(path, "context", "metadata.json")
    )


def input_hashes(inputs: dict) -> dict:
    """Each input file's sha256, by where it goes in the dataset (source/..., withheld/...), and one hash over
    them all.
    """
    from autodiscovery.context import build

    files = {f"source/{rel}": build.sha(p) for p, rel in inputs["source"].items()}
    files |= {f"withheld/{os.path.basename(p)}": build.sha(p) for p in inputs["documents"]}
    files |= {f"ocr/{os.path.basename(p)}": build.sha(p) for p in inputs["ocr"]}
    files = dict(sorted(files.items()))
    return {"files": files, "hash": build.hashlib.sha256(json.dumps(files).encode()).hexdigest()}


# the modules whose code makes a dataset's files. The check is not among them: it makes nothing, and runs on every
# use of a dataset, so a changed check re-checks the datasets built before it instead of refusing them.
CODE = ("build.py", "team.py", "ocr.py")
LOCK = "build.lock"  # in .context/: held while the dataset is built or checked
FAILED = (
    "failed.json"  # in .context/: why the last build stopped, for the commands that waited on it
)


def build_identity(args: argparse.Namespace, inputs_hash: str) -> dict:
    """How a dataset is built, beyond its inputs: the input files' hash, the context and audit models, a hash of
    each agent's effective prompt (built-in plus any --prompt_dir change), and a hash of the context-build code.
    """
    from autodiscovery.context import build
    from autodiscovery.context.team import effective_prompts

    here = os.path.dirname(os.path.abspath(__file__))
    code = build.hashlib.sha256()
    for name in CODE:
        with open(os.path.join(here, name), "rb") as f:
            code.update(name.encode() + b"\0" + f.read() + b"\0")
    return {
        "inputs": inputs_hash,
        "context_model": args.context_model,
        "context_audit_model": args.context_audit_model,
        "prompts": {
            k: build.hashlib.sha256(v.encode()).hexdigest()
            for k, v in sorted(effective_prompts(args.prompt_dir).items())
        },
        "code": code.hexdigest(),
    }


def identity_differences(was: dict | None, now: dict) -> list[str]:
    """What differs between a dataset's recorded build identity and this command's, in words."""
    if was is None:
        return ["it was built before builds recorded how they were built"]
    out = []
    if was.get("inputs") != now["inputs"]:
        out.append("its inputs differ")
    for key, what in (
        ("context_model", "context model"),
        ("context_audit_model", "audit model"),
    ):
        if was.get(key) != now[key]:
            out.append(f"built with a different {what}: {was.get(key)} (now {now[key]})")
    prompts = sorted(
        k
        for k in (was.get("prompts") or {}).keys() | now["prompts"].keys()
        if (was.get("prompts") or {}).get(k) != now["prompts"].get(k)
    )
    if prompts:
        out.append("prompts changed: " + ", ".join(prompts))
    if was.get("code") != now["code"]:
        out.append("built by another version of the context-build code")
    return out


def content_hash(dataset: str) -> str:
    """One sha256 over every file a run is given (context/ and source/), by path."""
    from autodiscovery.context import build

    files = {}
    for given in GIVEN:
        for root, dirs, names in os.walk(os.path.join(dataset, given)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for n in names:
                path = os.path.join(root, n)
                files[os.path.relpath(path, dataset)] = build.sha(path)
    return build.hashlib.sha256(json.dumps(dict(sorted(files.items()))).encode()).hexdigest()


def record_dataset(out: str, dataset: str) -> dict:
    """Write OUT/.context/dataset.json: which dataset the run in OUT used (its name, its path from the workspace,
    WORKSPACE/data/<name> -> data/<name>, and the hash of what a run is given), so its page shows that dataset
    and can refuse one that has changed since.
    """
    record = {
        "name": os.path.basename(dataset),
        "path": os.path.relpath(dataset, os.path.dirname(os.path.dirname(dataset))),
        "hash": content_hash(dataset),
    }
    os.makedirs(os.path.join(out, ".context"), exist_ok=True)
    with open(os.path.join(out, ".context", "dataset.json"), "w") as f:
        json.dump(record, f, indent=1)
    return record


class BuildLock:
    """A lock on a dataset: ``.context/build.lock``, locked with flock(2), so the operating system releases it
    when its process ends, crashed or not. A build holds it alone (`shared` False) and writes its process id in
    it, for the message of a command that waits; a run that only uses the dataset holds it shared with other
    such runs, writes nothing, and waits only for a build under way (and takes no lock on a dataset that has no
    lock file, built before there was one). `waited` says whether it had to wait, and `since` from when.
    """

    def __init__(self, dataset: str, shared: bool = False):
        self.dataset, self.shared, self.waited, self.since = dataset, shared, False, None
        self.file = None

    def __enter__(self) -> BuildLock:
        import fcntl
        import time

        path = os.path.join(self.dataset, ".context", LOCK)
        if self.shared:
            if not os.path.exists(path):
                return self
            self.file = open(path)  # noqa: SIM115
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.file = open(path, "a+")  # noqa: SIM115
        mode = fcntl.LOCK_SH if self.shared else fcntl.LOCK_EX
        try:
            fcntl.flock(self.file, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.seek(0)
            holder = self.file.read().strip() or "?"
            print(
                f"dataset: {self.dataset} is being built or checked by process {holder}: waiting for it",
                file=sys.stderr,
            )
            self.waited, self.since = True, time.time()
            fcntl.flock(self.file, mode)
        if not self.shared:
            self.file.seek(0)
            self.file.truncate()
            self.file.write(str(os.getpid()))
            self.file.flush()
        return self

    def __exit__(self, *exc) -> None:
        import fcntl

        if self.file is not None:
            fcntl.flock(self.file, fcntl.LOCK_UN)
            self.file.close()


def _failed(dataset: str, code: int | str | None, message: str) -> None:
    """Record why this build stopped, in .context/failed.json, for the commands waiting on it."""
    import time

    with open(os.path.join(dataset, ".context", FAILED), "w") as f:
        json.dump(
            {"pid": os.getpid(), "time": time.time(), "exit_code": code, "message": message}, f
        )


def _foreign(dataset: str) -> bool:
    """Whether the folder is no dataset built here: it holds something, but no record of a build's inputs, and
    more than a lock or a failed build's record.
    """
    if not os.path.isdir(dataset) or os.path.exists(
        os.path.join(dataset, ".context", "inputs.json")
    ):
        return False
    top = set(os.listdir(dataset))
    if top - {".context"}:
        return True
    inner = set(os.listdir(os.path.join(dataset, ".context"))) if top else set()
    return bool(inner - {LOCK, FAILED})


def write_dataset_page(dataset: str) -> str | None:
    """After a dataset is built and checked, write its part of the workspace page (data/<name>/page.js). A page
    that cannot be written is a warning: the dataset stands. Returns its path, or None.
    """
    from autodiscovery.context import page

    try:
        return page.write_dataset(dataset)
    except (SystemExit, OSError) as e:
        print(f"warning: the dataset's page was not written: {e}", file=sys.stderr)
        return None


def prepare(args: argparse.Namespace) -> str:
    """The dataset folder (the one ``--datalib_dir``), built from ``args.input`` when there is one and checked;
    return its path. Built before the same way from the same inputs, it is used as it is; otherwise refused.

    The build and the check hold the dataset's lock (BuildLock): of several commands started at once on a
    dataset not yet built, one builds it and the others wait, then use it as it is. One that waited for a build
    that did not finish says why and stops, rather than building again.

    Exits with 4 at the spend cap and 3 when the check fails.
    """
    from autodiscovery.context import check

    dataset = os.path.abspath(args.datalib_dir[0])
    if not args.input:
        if not is_dataset(dataset):
            raise SystemExit(
                f"auto-discovery: {dataset} is not a built dataset: build it with --input"
            )
        with BuildLock(dataset, shared=True):
            if not check.main(dataset):
                raise SystemExit(3)
        return dataset
    inputs = sort_inputs(args.input)
    if not inputs["documents"]:
        raise SystemExit("auto-discovery: no PDF among the --input paths")
    resolve_models(args)
    if os.path.isdir(dataset) and _foreign(dataset):
        raise SystemExit(
            f"auto-discovery: {dataset} is not empty and is no dataset built here: give a new folder "
            "as --datalib_dir"
        )
    with BuildLock(dataset) as lock:
        failed = os.path.join(dataset, ".context", FAILED)
        if lock.waited and not is_dataset(dataset):
            why = {}
            if os.path.exists(failed):
                with open(failed) as f:
                    why = json.load(f)
            if why.get("time", 0) >= lock.since or os.path.exists(
                os.path.join(dataset, ".context", "inputs.json")
            ):
                print(
                    f"auto-discovery: the build of {dataset} this command waited for did not finish: "
                    + (
                        why.get("message") or "its process ended without saying why"
                        if why.get("time", 0) >= lock.since
                        else "its process ended without saying why"
                    )
                    + "; nothing was run on it. The same command again resumes the build from its kept "
                    "replies.",
                    file=sys.stderr,
                )
                code = why.get("exit_code") if why.get("time", 0) >= lock.since else 1
                raise SystemExit(code if isinstance(code, int) else 1)
        return _prepare_inputs(args, dataset, inputs)


def _prepare_inputs(args: argparse.Namespace, dataset: str, inputs: dict) -> str:
    """prepare() with --input, under the dataset's lock."""
    from autodiscovery.context import check

    hashes = input_hashes(inputs)
    identity = build_identity(args, hashes["hash"])
    record = os.path.join(dataset, ".context", "inputs.json")
    id_record = os.path.join(dataset, ".context", "identity.json")
    if os.path.exists(record):
        with open(record) as f:
            was = json.load(f)
        if was["hash"] != hashes["hash"]:
            changed = sorted(
                k
                for k in was["files"].keys() | hashes["files"].keys()
                if was["files"].get(k) != hashes["files"].get(k)
            )
            raise SystemExit(
                f"auto-discovery: {dataset} was built from other inputs ({', '.join(changed[:5])}"
                f"{', ...' if len(changed) > 5 else ''} differ): give the dataset a new name, a new "
                "--datalib_dir, so that the runs on this one keep what they cite"
            )
        was_id = None
        if os.path.exists(id_record):
            with open(id_record) as f:
                was_id = json.load(f)
        differs = identity_differences(was_id, identity)
        if differs:
            raise SystemExit(
                f"auto-discovery: {dataset} was built another way ({'; '.join(differs)}): it is not built "
                "again in place, so that the runs on it keep what they cite; give the dataset a new name, a "
                "new --datalib_dir (a run with no --input can still use it as it is)"
            )
        if is_dataset(dataset):
            print(f"dataset: {dataset} was built from these inputs, the same way: used as it is")
            if not check.main(dataset):
                raise SystemExit(3)
            return dataset
    elif _foreign(dataset):
        raise SystemExit(
            f"auto-discovery: {dataset} is not empty and is no dataset built here: give a new folder "
            "as --datalib_dir"
        )
    if os.path.exists(os.path.join(dataset, ".context", FAILED)):
        os.remove(os.path.join(dataset, ".context", FAILED))
    try:
        state = _build(args, dataset, inputs, hashes, identity, record, id_record)
    except SystemExit as e:
        _failed(dataset, e.code if isinstance(e.code, int) else 1, getattr(e, "why", str(e.code)))
        raise
    except BaseException as e:
        _failed(dataset, 1, f"{type(e).__name__}: {e}")
        raise
    cost = state["cost"]
    print(
        f"dataset: ${cost['usd']:.2f} ({cost['calls']} model calls, "
        f"{cost['cached_calls']} replayed from kept replies), ${cost['total_usd']:.2f} in all for this dataset; "
        + ", ".join(f"{k} ${v['usd']:.2f}" for k, v in cost["stages"].items())
    )
    for m, v in cost["by_model"].items():
        print(
            f"dataset: {m}: {v['calls']} calls, {v['prompt_tokens']:,} prompt tokens "
            f"({v['cached_prompt_tokens']:,} read from the prompt cache), {v['completion_tokens']:,} "
            f"completion tokens; ${v['usd']:.2f} at its input, cache-read and output rates"
        )
    if not check.main(dataset):
        raise SystemExit(3)
    write_dataset_page(dataset)
    return dataset


def _build(args, dataset, inputs, hashes, identity, record, id_record) -> dict:
    """Write the dataset's records of how it is built, its OCR records, then build it: build.json's state."""
    from autodiscovery.context import build
    from autodiscovery.context.team import BudgetExceeded, Team

    with open(record, "w") as f:
        json.dump(hashes, f, indent=1)
    with open(id_record, "w") as f:
        json.dump(identity, f, indent=1)
    records = ocr_records(dataset, inputs["documents"], inputs["ocr"], args.ocr_command)
    team = Team(
        args.context_model,
        os.path.join(dataset, ".context", "llm"),
        args.context_max_usd,
        args.prompt_dir,
        args.context_audit_model,
    )
    try:
        state = build.build(
            dataset,
            None,
            inputs["documents"],
            records,
            inputs["source"],
            team,
        )
    except BudgetExceeded as e:
        why = (
            "the dataset's build stopped at the spend cap, before the review was done; nothing was run on "
            f"it: {e}"
        )
        print(f"auto-discovery: {why}", file=sys.stderr)
        stop = SystemExit(4)
        stop.why = why  # for the commands waiting on this build
        raise stop from e
    except RuntimeError as e:  # an agent's reply that could not be used, said plainly
        raise SystemExit(f"auto-discovery: the dataset's build stopped: {e}") from e
    return state
