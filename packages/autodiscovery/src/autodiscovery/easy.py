r"""Simplified CLI for AutoDiscovery.

Accepts all user-facing parameters as flat CLI args, builds the metadata
file that the engine expects, and calls ``run.main()`` directly.

Usage::

    uv run --package autodiscovery python -m autodiscovery.easy \
        --name "Plant growth study" \
        --description "Field trial measurements of plant height under varying fertilizer" \
        --intent "Focus on dose-response relationships" \
        --n_experiments 20 \
        --out_dir ./results \
        data/measurements.csv data/treatments.csv

Datasets are positional arguments (file paths).  The wrapper links them
into a working directory, generates an ``asta``-format ``metadata.json``
next to the links, and invokes the engine.  With ``--dataset_metadata`` the
metadata is one written beforehand, which names its datasets itself.  With
``--input``, the metadata and a data library are built from the documents
that describe the data (``autodiscovery.context``), and the run is given a
copy of them.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from autodiscovery import context
from autodiscovery.args import add_agent_prompt_arguments, add_model_arguments
from autodiscovery.dataset import link_dataset
from autodiscovery.llm import ModelError


def _sniff_columns(path: Path) -> list[dict[str, str]] | None:
    """Read CSV/TSV headers and return column entries with empty descriptions."""
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv"):
        return None
    try:
        # UTF-8 (with or without a BOM) rather than the platform default, which on
        # Windows would garble non-ASCII column names.
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            dialect = csv.Sniffer().sniff(f.read(8192))
            f.seek(0)
            reader = csv.reader(f, dialect)
            headers = next(reader)
        return [{"name": h.strip(), "description": ""} for h in headers if h.strip()]
    except Exception:
        return None


def _build_metadata(
    *,
    name: str,
    description: str,
    domain: str | None,
    intent: str | None,
    dataset_paths: list[Path],
    dataset_descriptions: list[str] | None,
    work_dir: str,
) -> dict:
    """Build an asta-format metadata dict from CLI inputs.

    Dataset names are stored as paths relative to *work_dir* so that
    ``get_datasets_fpaths`` (which joins the metadata directory with the
    name) resolves them correctly.  The caller is responsible for
    symlinking files/directories into *work_dir* so those relative paths
    actually exist.
    """
    datasets = []
    for i, path in enumerate(dataset_paths):
        desc = (
            dataset_descriptions[i]
            if dataset_descriptions and i < len(dataset_descriptions)
            else ""
        )
        if path.is_dir():
            # For directory datasets, walk recursively and add each file.
            # The description applies to the directory as a whole, so attach
            # it only to the first file to avoid repeating it per-file.
            first = True
            for child in sorted(path.rglob("*")):
                if child.is_file() and not any(
                    p.startswith(".") for p in child.relative_to(path).parts
                ):
                    rel = str(Path(path.name) / child.relative_to(path))
                    entry: dict = {
                        "name": rel,
                        "description": desc if first else "",
                    }
                    columns = _sniff_columns(child)
                    if columns:
                        entry["columns"] = {"raw": columns}
                    datasets.append(entry)
                    first = False
        else:
            entry = {
                "name": path.name,
                "description": desc,
            }
            columns = _sniff_columns(path)
            if columns:
                entry["columns"] = {"raw": columns}
            datasets.append(entry)

    metadata: dict = {
        "description": description,
        "datasets": datasets,
    }
    if domain:
        metadata["domain"] = domain
    if intent:
        metadata["intent"] = intent
    if name:
        metadata["name"] = name
    return metadata


def _text_or_file(value: str) -> str:
    """Return ``value``, or the contents of the file it names when it starts with ``@``.

    Long or quoted text is easier to pass from a file: Windows PowerShell 5.1, for
    one, drops double quotes inside an argument to a native program.
    """
    if not value.startswith("@"):
        return value
    path = Path(value[1:])
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"no such file: {path}")
    return path.read_text(encoding="utf-8-sig")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the simplified CLI."""
    parser = argparse.ArgumentParser(
        prog="auto-discovery",
        description="Simplified AutoDiscovery CLI — flat args, no metadata file required.",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('asta-autodiscovery')}",
    )

    # -- Datasets (positional) -----------------------------------------------
    parser.add_argument(
        "datasets",
        nargs="*",
        help=(
            "Paths to dataset files or directories (CSV, TSV, JSON, etc.); with --input, "
            "files only: SQLite databases (.db, .sqlite, .sqlite3), .csv or .tsv"
        ),
    )
    parser.add_argument(
        "--dataset_metadata",
        type=str,
        help=(
            "A metadata.json to run on as it is, instead of building one from the dataset "
            "paths, --description and --dataset_description: its description, and each "
            "dataset with its description and columns. A dataset's name is its path "
            "relative to this file. --name, --domain and --intent still apply."
        ),
    )

    # -- Run info ------------------------------------------------------------
    run = parser.add_argument_group("run info")
    run.add_argument("--name", type=str, default="", help="Short title for the run")
    run.add_argument(
        "--description",
        type=_text_or_file,
        default="",
        help="Dataset context: provenance, collection method, known gaps (or @file)",
    )
    run.add_argument("--domain", type=str, help="Research domain (e.g. Genomics)")
    run.add_argument(
        "--intent",
        type=_text_or_file,
        help="High-level exploration guidance, or @file (maps to --user_query in the engine)",
    )
    run.add_argument(
        "--dataset_description",
        type=_text_or_file,
        action="append",
        dest="dataset_descriptions",
        help="Per-dataset description, or @file (repeat once per dataset, in order)",
    )

    # -- Output --------------------------------------------------------------
    out = parser.add_argument_group("output")
    out.add_argument(
        "--out_dir",
        type=str,
        help="Output directory for results: the run's folder (required unless --context_only)",
    )

    # -- Experiment configuration --------------------------------------------
    exp = parser.add_argument_group("experiment configuration")
    exp.add_argument(
        "--n_experiments",
        type=int,
        help="Number of experiments to run (required unless --context_only)",
    )
    exp.add_argument(
        "--exploration_weight",
        type=float,
        default=2.0,
        help="Higher = broader exploration (default: 2.0)",
    )
    exp.add_argument(
        "--surprisal_width",
        type=float,
        default=0.2,
        help="Surprise threshold; lower = more sensitive (default: 0.2)",
    )
    exp.add_argument(
        "--evidence_weight",
        type=float,
        default=2.0,
        help="How much to trust experimental results (default: 2.0)",
    )
    exp.add_argument(
        "--mcts_selection",
        type=str,
        choices=["ucb1", "ucb1_recursive", "pw", "pw_all", "beam_search"],
        default="pw",
        help="MCTS selection strategy (default: pw)",
    )
    add_agent_prompt_arguments(exp)
    exp.add_argument(
        "--datalib_dir",
        type=str,
        action="append",
        default=[],
        help=(
            "A read-only directory (reference code, lookup tables, documentation) the "
            "experiments may read, in addition to the datasets. Repeatable. Its README.md, "
            "if any, describes it to the agents. With --input, or when it is a dataset built "
            "with --input, it means the dataset folder instead (WORKSPACE/data/<name>), given alone: "
            "the run gets its context/ and source/ and never its withheld/"
        ),
    )

    # -- Context from documents ----------------------------------------------
    context.add_arguments(parser.add_argument_group("context from documents"))

    # -- Advanced (mirrors ArgParser defaults) -------------------------------
    adv = parser.add_argument_group("advanced")
    add_model_arguments(adv)
    adv.add_argument("--embedding_dimensions", type=int)
    adv.add_argument("--temperature", type=float, default=1.0)
    adv.add_argument("--belief_temperature", type=float, default=1.0)
    adv.add_argument(
        "--reasoning_effort", type=str, choices=["low", "medium", "high"], default="medium"
    )
    adv.add_argument(
        "--belief_reasoning_effort",
        type=str,
        choices=["minimal", "low", "medium", "high"],
        default="low",
    )
    adv.add_argument("--k_experiments", type=int, default=8, help="Branching factor")
    adv.add_argument("--n_warmstart", type=int, default=0)
    adv.add_argument("--batch_size", type=int, default=2)
    adv.add_argument("--n_threads", type=int, default=2)
    adv.add_argument(
        "--belief_mode",
        type=str,
        choices=["boolean", "boolean_cat", "categorical", "categorical_numeric", "gaussian"],
        default="boolean_cat",
    )
    adv.add_argument("--run_eda", action=argparse.BooleanOptionalAction, default=False)
    adv.add_argument("--experiment_first", action=argparse.BooleanOptionalAction, default=False)
    adv.add_argument("--dedupe", action=argparse.BooleanOptionalAction, default=False)
    adv.add_argument(
        "--backend",
        type=str,
        choices=["local", "process", "modal"],
        default="process",
    )
    adv.add_argument("--code_timeout", type=int, default=30 * 60)
    adv.add_argument("--n_belief_samples", type=int, default=5)
    adv.add_argument("--kl_scale", type=float, default=5.0)
    adv.add_argument(
        "--reward_mode",
        type=str,
        choices=["belief", "kl", "belief_and_kl"],
        default="belief",
    )

    return parser


def _write_workspace_page(dataset: str) -> str | None:
    """After a dataset is built and checked (--context_only), write the page of the workspace that holds it,
    WORKSPACE/index.html for WORKSPACE/data/<name>, so the dataset can be reviewed before any run. A page that
    cannot be written is a warning: the dataset stands. Returns the page's path, or None.
    """
    from autodiscovery.context import page

    data_dir = os.path.dirname(os.path.abspath(dataset))
    if os.path.basename(data_dir) != "data":
        return None  # not in a workspace's data/
    try:
        path = page.write_workspace(os.path.dirname(data_dir))
    except (SystemExit, OSError) as e:
        print(f"warning: the workspace page was not written: {e}", file=sys.stderr)
        return None
    print(f"page: {path}")
    return path


def cli_main(argv: list[str] | None = None) -> None:
    """Entry point: parse args, build metadata, and run the engine."""
    # Never fail a run over printing a character the console or pipe cannot encode:
    # piped or redirected output on Windows is cp1252, and model text is not.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    parser = build_parser()
    args = parser.parse_args(argv)

    # A dataset folder (WORKSPACE/data/<name>): built from --input, or built before. Either way it is the one
    # --datalib_dir, the data come only from it, and --datalib_dir has none of its plain meaning.
    dataset_mode = bool(args.input) or any(context.is_dataset(d) for d in args.datalib_dir)
    if dataset_mode:
        what = "--input" if args.input else f"the built dataset {args.datalib_dir}"
        if len(args.datalib_dir) != 1:
            parser.error(
                f"with {what}, give the dataset folder (WORKSPACE/data/<name>) as the one --datalib_dir"
            )
        if args.datasets:
            parser.error(
                f"with {what}, the data come only through --input: give no dataset paths "
                f"({', '.join(args.datasets)})"
            )
        if args.dataset_metadata:
            parser.error(
                f"with {what}, the dataset's metadata is built: give no --dataset_metadata"
            )
        if args.description or args.dataset_descriptions:
            parser.error(
                f"with {what}, the dataset's description is written from the documents: "
                "give no --description or --dataset_description"
            )
        if args.backend == "modal":
            parser.error(
                "a dataset folder is given to the run from this machine, which --backend modal cannot "
                "reach: use --backend process or local"
            )
    elif args.context_only:
        parser.error("--context_only needs --input, or a built dataset as --datalib_dir")
    if args.input and not context.sort_inputs(args.input)["data"]:
        parser.error("--input needs a data file (.db, .sqlite, .sqlite3, .csv, .tsv)")
    if not args.context_only:
        if args.n_experiments is None:
            parser.error("the following arguments are required: --n_experiments")
        if not args.out_dir:
            parser.error("the following arguments are required: --out_dir")

    # Resolve dataset paths
    given_metadata = None
    if args.dataset_metadata:
        if args.datasets or args.description or args.dataset_descriptions:
            parser.error(
                "--dataset_metadata already names and describes the datasets: "
                "give no dataset paths, --description or --dataset_description with it"
            )
        metadata_path = Path(args.dataset_metadata).resolve()
        if not metadata_path.is_file():
            parser.error(f"Dataset metadata not found: {metadata_path}")
        given_metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        args.datasets = [
            str(metadata_path.parent / d["name"]) for d in given_metadata.get("datasets", [])
        ]
    elif not args.datasets and not dataset_mode:  # data may come as --input or a dataset folder
        parser.error("give dataset paths, --input or --dataset_metadata")
    dataset_paths = [Path(p).resolve() for p in args.datasets]
    for p in dataset_paths:
        if not p.exists():
            parser.error(f"Dataset path not found: {p}")

    # Check the model flags here, before any directory is created, so a bad flag
    # or missing provider configuration reads as a flag error like any other
    # rather than a traceback out of the engine. run.main() checks them again;
    # the check is pure and cheap, so the duplicate costs nothing.
    from autodiscovery.run import resolve_model_args

    try:
        resolve_model_args(args)
        if args.input:
            context.resolve_models(args)
    except ModelError as e:
        raise SystemExit(f"{parser.prog}: error: {e}") from e

    # A dataset folder: built from --input, or used as it was built, and checked. The run is given copies of
    # its context/, source/ and lib/ on their own, as its data library and its metadata: beside them in the
    # dataset are what the agents must not read.
    if dataset_mode:
        if args.out_dir and os.path.exists(os.path.join(args.out_dir, "args.json")):
            parser.error(
                f"{os.path.abspath(args.out_dir)} already holds a run: use a new --out_dir"
            )
        built = context.prepare(args)
        print(f"dataset: {built}")
        if args.context_only:
            _write_workspace_page(built)
            return

    # Create a working directory with links to datasets + metadata.json.
    # Links let the sandbox (which chdir's to work_dir) find files by relative
    # path without copying potentially large data; link_dataset copies only
    # where the platform allows no link.
    from autodiscovery.agents import CodeExecutionUnavailableError

    temp_dirs = []  # the engine leaves deleting them to its caller; nothing in them outlives the run
    try:
        if dataset_mode:
            # context/ and source/, copied side by side alone in a temporary directory, one data
            # library dir each, so nothing reaches withheld/
            temp_dirs.append(tempfile.mkdtemp(prefix="autodiscovery_context_"))
            given_dirs = [
                shutil.copytree(os.path.join(built, d), os.path.join(temp_dirs[-1], d))
                for d in context.GIVEN
                if os.path.isdir(os.path.join(built, d)) and os.listdir(os.path.join(built, d))
            ]
            metadata_path = Path(temp_dirs[-1]) / "context" / "metadata.json"
            given_metadata = json.loads(metadata_path.read_text())
            dataset_paths = [
                Path(os.path.normpath(metadata_path.parent / d["name"]))
                for d in given_metadata["datasets"]
            ]
            args.datalib_dir = given_dirs
            context.record_dataset(os.path.abspath(args.out_dir), built)
        temp_dirs.append(tempfile.mkdtemp(prefix="autodiscovery_work_"))
        _run_in_work_dir(args, dataset_paths, temp_dirs[-1], given_metadata)
    except CodeExecutionUnavailableError as e:
        raise SystemExit(f"{parser.prog}: error: {e}") from e
    finally:
        for d in temp_dirs:
            shutil.rmtree(d, ignore_errors=True)


def _run_in_work_dir(
    args: argparse.Namespace,
    dataset_paths: list[Path],
    work_dir: str,
    given_metadata: dict | None = None,
) -> None:
    """Link the datasets into ``work_dir``, write the metadata and run the engine.

    ``given_metadata`` (``--dataset_metadata``) is written as it was given, except
    that each dataset is named by its file name, which is where it is linked in
    ``work_dir``, and that ``--name``, ``--domain`` and ``--intent`` are set when given.
    """
    for p in dataset_paths:
        dst = os.path.join(work_dir, p.name)
        if not os.path.exists(dst):
            link_dataset(str(p), dst)

    if given_metadata is not None:
        metadata = dict(given_metadata)
        metadata["datasets"] = [
            {**d, "name": p.name}
            for d, p in zip(given_metadata.get("datasets", []), dataset_paths, strict=True)
        ]
        for key in ("name", "domain", "intent"):
            if getattr(args, key):
                metadata[key] = getattr(args, key)
    else:
        metadata = _build_metadata(
            name=args.name,
            description=args.description,
            domain=args.domain,
            intent=args.intent,
            dataset_paths=dataset_paths,
            dataset_descriptions=args.dataset_descriptions,
            work_dir=work_dir,
        )
    metadata_path = os.path.join(work_dir, "metadata.json")
    with open(metadata_path, "w") as f:
        json.dump(metadata, f, indent=2)

    print(f"Metadata written to {metadata_path}")
    print(f"Working directory: {work_dir}")

    # Build a Namespace that run.main() expects (mirroring ArgParser defaults)
    from argparse import Namespace

    engine_args = Namespace(
        dataset_metadata=metadata_path,
        dataset_metadata_type="asta",
        out_dir=os.path.abspath(args.out_dir),
        work_dir=work_dir,
        n_experiments=args.n_experiments,
        model=args.model,
        generator_model=args.generator_model,
        belief_model=args.belief_model,
        vision_model=args.vision_model,
        embedding_model=args.embedding_model,
        embedding_dimensions=args.embedding_dimensions,
        temperature=args.temperature,
        belief_temperature=args.belief_temperature,
        reasoning_effort=args.reasoning_effort,
        belief_reasoning_effort=args.belief_reasoning_effort,
        user_query=args.intent,
        exploration_weight=args.exploration_weight,
        surprisal_width=args.surprisal_width,
        evidence_weight=args.evidence_weight,
        mcts_selection=args.mcts_selection,
        k_experiments=args.k_experiments,
        n_warmstart=args.n_warmstart,
        batch_size=args.batch_size,
        n_threads=args.n_threads,
        belief_mode=args.belief_mode,
        run_eda=args.run_eda,
        experiment_first=args.experiment_first,
        backend=args.backend,
        code_timeout=args.code_timeout,
        n_belief_samples=args.n_belief_samples,
        kl_scale=args.kl_scale,
        reward_mode=args.reward_mode,
        prompt_dir=os.path.abspath(args.prompt_dir) if args.prompt_dir else None,
        sandbox_package=args.sandbox_package,
        experiment_max_usd=args.experiment_max_usd,
        max_revisions=args.max_revisions,
        harness=args.harness,
        harness_model=args.harness_model,
        # Defaults for args the easy CLI doesn't expose
        timestamp_dir=False,
        delete_work_dir=True,
        continue_from_dir=None,
        continue_from_json=None,
        only_save_results=False,
        allow_generate_experiments=True,
        k_parents=10,
        implicit_bayes_posterior=False,
        use_binary_reward=False,
        dedupe=args.dedupe,
        use_online_beliefs=False,
        warmstart_experiments=None,
        bucket_path=None,
        datalib_dir=[os.path.abspath(d) for d in args.datalib_dir],
        use_beam_search=False,
        use_modal_sandbox=False,
        beam_width=8,
        pw_k=1.0,
        pw_alpha=0.5,
        agent_usage_mode="per_response",
    )

    from autodiscovery.run import run_and_report

    run_and_report(engine_args)


if __name__ == "__main__":
    cli_main()
