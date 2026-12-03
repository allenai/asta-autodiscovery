import json
import os
import shutil
import stat

from autodiscovery.datalib import describe as describe_datalib
from autodiscovery.utils import fetch_from_s3


def load_blade_metadata(info_path: str) -> dict:
    with open(info_path, encoding="utf-8") as file:
        return json.load(file)


def load_info_metadata(info_path: str) -> dict:
    with open(info_path, encoding="utf-8") as file:
        return json.load(file)


def get_blade_description(info_path: str) -> str:
    """Generate a human-readable description of the dataset based on its metadata.

    Args:
        info_path: Path to info.json file

    Returns:
        str: Formatted description of the dataset
    """
    metadata = load_blade_metadata(info_path)
    data = metadata.get("data_desc", {})

    description = []

    # Add header
    description.append("Dataset Description")

    # Add dataset section
    description.append("\nDatasets:")

    # Extract dataset name from second-to-last folder in data_path
    data_path = metadata.get("data_path", "")
    dataset_name = os.path.basename(os.path.dirname(data_path)) or "Unnamed Dataset"
    description.append(f"Dataset Name: {dataset_name}")

    dataset_desc = data.get("dataset_description", "No description available.")
    description.append(f"Dataset Description: {dataset_desc}")

    # Add columns
    description.append("\nColumns:")
    fields = data.get("fields", [])
    for field in fields:
        col_name = field.get("column", "Unnamed")
        col_desc = field.get("properties", {}).get("description", "No description available.")
        description.append(f"\n{col_name}:")
        description.append(f"  {col_desc}")

    return "\n".join(description)


def load_ai2_metadata(info_path: str) -> dict:
    with open(info_path, encoding="utf-8") as file:
        return json.load(file)


def get_ai2_description(ai2_metadata_path: str) -> str:
    """Generate a human-readable description of the AI2 dataset based on its metadata.

    Args:
        ai2_metadata_path: Path to the AI2-style metadata JSON file

    Returns:
        str: Formatted description of the dataset
    """
    metadata = load_ai2_metadata(ai2_metadata_path)

    description = []

    # Add header
    description.append("Dataset Description")

    # Add dataset section
    description.append("\nDatasets:")
    for dataset in metadata.get("datasets", []):
        name = dataset.get("name", "Unnamed Dataset")
        desc = dataset.get("description", "No description available.")
        description.append(f"Dataset Name: {name}")
        description.append(f"Dataset Description: {desc}")

        # Add columns
        description.append("\nColumns:")
        for col in dataset.get("columns", {}).get("raw", []):
            col_name = col.get("name", "Unnamed")
            col_desc = col.get("description", "No description available.")
            description.append(f"\n{col_name}:")
            description.append(f"  {col_desc}")

    return "\n".join(description)


def load_dataset_metadata(dataset_metadata_path: str, dataset_metadata_key: str = None) -> dict:
    with open(dataset_metadata_path, encoding="utf-8") as file:
        dataset_metadata = json.load(file)
    if dataset_metadata_key is not None:
        dataset_metadata = dataset_metadata[dataset_metadata_key]
    return dataset_metadata


def get_dataset_description(dataset_metadata_path: str) -> str:
    """Generate a human-readable description of the dataset based on its metadata.

    Args:
        dataset_metadata_path: Path to the dataset metadata JSON file

    Returns:
        str: Formatted description of the dataset
    """
    metadata = load_dataset_metadata(dataset_metadata_path)
    description = []

    # Add header
    description.append("##### DATASET DESCRIPTION #####")
    # Add dataset info
    description.append("\n### DATASETS: ###\n")
    for dataset in metadata["datasets"]:
        description.append(f"Dataset Name: {dataset['name']}")
        if dataset.get("description"):
            description.append(f"Dataset Description: {dataset['description']}")
        if "columns" in dataset and "raw" in dataset["columns"]:
            description.append("\n### COLUMNS: ###")
            for col in dataset["columns"]["raw"]:
                description.append(f"\n{col['name']}:")
                description.append(f"  {col['description']}")
    return "\n".join(description)


def get_asta_description(dataset_metadata_path: str) -> str:
    """Generate a human-readable description of the dataset based on its metadata.

    Args:
        dataset_metadata_path: Path to the dataset metadata JSON file

    Returns:
        str: Formatted description of the dataset
    """
    metadata = load_dataset_metadata(dataset_metadata_path)
    description = []

    # Add header
    description.append("##### DATASET DESCRIPTION #####")
    description.append(metadata.get("description", ""))
    # Add dataset info
    description.append("\n### DATASETS: ###\n")
    for dataset in metadata["datasets"]:
        description.append(f"Dataset Name: {dataset['name']}")
        if dataset.get("description"):
            description.append(f"Dataset Description: {dataset['description']}")
        if "columns" in dataset and "raw" in dataset["columns"]:
            description.append("\n### COLUMNS: ###")
            for col in dataset["columns"]["raw"]:
                description.append(f"\n{col['name']}:")
                description.append(f"  {col['description']}")
    return "\n".join(description)


def resolve_local_dataset_source(dataset_fpath: str) -> str:
    """Resolve a dataset path to an existing local file.

    ``get_datasets_fpaths`` resolves dataset names relative to the metadata
    file's directory, but the webstack stores uploads in a ``data/`` subdirectory
    alongside ``metadata.json`` (the same convention modal's ``bucket_path``
    uses). When the metadata-relative path does not exist, fall back to that
    ``data/`` copy so process/local backends symlink the real file rather than a
    dangling path. Returns the absolute path (original if no ``data/`` copy).
    """
    abs_src = os.path.abspath(dataset_fpath)
    if not os.path.exists(abs_src):
        alt_src = os.path.join(os.path.dirname(abs_src), "data", os.path.basename(abs_src))
        if os.path.exists(alt_src):
            return alt_src
    return abs_src


def _hard_link_or_copy(src: str, dst: str) -> None:
    """Hard-link the file ``src`` at ``dst``, or copy it where that is not possible.

    A read-only file is copied, and the copy made writable. A hard link shares
    the read-only attribute, and Windows will not delete a read-only file, so
    the working directory could not be removed afterwards without changing the
    attribute on the user's own file.
    """
    if os.access(src, os.W_OK):
        try:
            os.link(src, dst)
            return
        except FileExistsError:
            raise
        except OSError:
            pass
    shutil.copy2(src, dst)
    os.chmod(dst, os.stat(dst).st_mode | stat.S_IWRITE)


def link_dataset(src: str, dst: str) -> None:
    """Make the dataset at ``src`` reachable at ``dst`` in a run's working directory.

    A symlink first, so nothing is copied. Windows refuses symlinks without
    Developer Mode or an administrator token, so fall back to hard links: one for
    a file, and for a directory a new tree with a hard link per file. A hard link
    needs the same volume; a file that cannot be linked is copied. Copies live
    only as long as the working directory, which the CLI deletes when the run
    ends.
    """
    is_dir = os.path.isdir(src)
    try:
        os.symlink(src, dst, target_is_directory=is_dir)
        return
    except FileExistsError:
        raise
    except OSError:
        pass
    if is_dir:
        shutil.copytree(src, dst, copy_function=_hard_link_or_copy)
    else:
        _hard_link_or_copy(src, dst)
    if not _is_linked(src, dst):
        print(f"Could not link {src} into the working directory; it was copied there instead.")


def _is_linked(src: str, dst: str) -> bool:
    """Return whether ``dst`` shares its storage with ``src`` (every file, for a directory)."""
    if not os.path.isdir(src):
        return os.path.samefile(src, dst)
    for root, _, files in os.walk(src):
        for name in files:
            path = os.path.join(root, name)
            if not os.path.samefile(path, os.path.join(dst, os.path.relpath(path, src))):
                return False
    return True


def get_datasets_fpaths(dataset_metadata: str, is_blade=False) -> (list, str):
    is_s3 = dataset_metadata.startswith("s3")
    _dataset_metadata = dataset_metadata
    if is_s3:
        # Download the metadata and get the local path
        _dataset_metadata = fetch_from_s3([dataset_metadata])[0]
    # Read the json, loop through "datasets" key, then extract dataset path from "name" key
    with open(_dataset_metadata, encoding="utf-8") as file:
        obj = json.load(file)
    # Get the dataset paths
    datasets = []
    if not is_blade:
        for d in obj.get("datasets", []):
            datasets.append(d["name"])
    else:
        # Blade-style metadata
        datasets.append("data.csv")
    if is_s3:
        # Download the datasets using the s3 path and dataset names and get the local paths
        paths = fetch_from_s3(
            [os.path.join(os.path.dirname(dataset_metadata), d) for d in datasets]
        )
    else:
        paths = [os.path.join(os.path.dirname(_dataset_metadata), d) for d in datasets]

    return paths, _dataset_metadata


def get_load_dataset_experiment(
    dataset_paths,
    dataset_metadata,
    run_eda=False,
    dataset_metadata_type="asta",
    datalib_manifests=None,
):
    """Build the first experiment of a run: load the data and summarize it.

    ``datalib_manifests`` (see :mod:`autodiscovery.datalib`) are read-only
    directory trees provided alongside, or instead of, the metadata's datasets.
    Because a directory may hold any number of datasets in any layout, the
    experiment asks for it to be surveyed first rather than loaded wholesale.
    """
    datalib_manifests = datalib_manifests or []
    load_dataset_objective = "Load the dataset and generate summary statistics. "
    metadata_dir = os.path.dirname(os.path.abspath(dataset_metadata))
    steps = []
    if dataset_paths:
        steps.append(
            f"Load the dataset(s) at {[os.path.relpath(dp, metadata_dir) for dp in dataset_paths]}."
        )
    if datalib_manifests:
        steps.append(
            "Survey the read-only data library director(ies) at "
            f"{[m.path for m in datalib_manifests]}: use each README.md and the file layout "
            "to identify the dataset(s) they contain and how they are organized, then load "
            "the relevant ones (reading selectively or sampling if they are large)."
        )
    steps.append("Generate summary statistics for the dataset(s).")
    load_dataset_deliverables = "1. Dataset(s) loaded.\n2. Summary statistics generated."
    if run_eda:
        steps.append(
            "Perform some exploratory data analysis (EDA) on the dataset(s) to get a better understanding of the data."
        )
        load_dataset_deliverables += "\n3. Exploratory data analysis (EDA) performed."
    load_dataset_steps = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    if dataset_paths or not datalib_manifests:
        if dataset_metadata_type == "blade":
            load_dataset_objective += (
                f"Here is the dataset metadata:\n\n{get_blade_description(dataset_metadata)}"
            )
        elif dataset_metadata_type == "ai2":
            load_dataset_objective += (
                f"Here is the dataset metadata:\n\n{get_ai2_description(dataset_metadata)}"
            )
        elif dataset_metadata_type == "asta":
            load_dataset_objective += (
                f"Here is the dataset metadata:\n\n{get_asta_description(dataset_metadata)}"
            )
        else:  # DiscoveryBench-style
            load_dataset_objective += (
                f"Here is the dataset metadata:\n\n{get_dataset_description(dataset_metadata)}"
            )
    if datalib_manifests:
        load_dataset_objective += (
            "\n\nThe following read-only data library director(ies) are also provided:"
            f"\n\n{describe_datalib(datalib_manifests)}"
        )
    load_dataset_experiment = {
        "hypothesis": None,
        "experiment_plan": {
            "objective": load_dataset_objective,
            "steps": load_dataset_steps,
            "deliverables": load_dataset_deliverables,
        },
    }
    return load_dataset_experiment
