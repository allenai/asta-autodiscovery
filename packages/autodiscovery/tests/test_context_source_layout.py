"""The data as delivered: a folder lands in source/ under its own name, in its own layout."""

import os

from autodiscovery.context import build, sort_inputs


def test_a_project_given_whole_keeps_its_layout_in_source(tmp_path):
    """scripts/config.py finds ../data/ because the project's layout is kept as it shipped."""
    project = tmp_path / "project"
    (project / "scripts" / "util").mkdir(parents=True)
    (project / "data").mkdir()
    (project / "scripts" / "config.py").write_text("x = 1\n")
    (project / "scripts" / "util" / "io.py").write_text("y = 2\n")
    (project / "data" / "d.csv").write_text("a\n1\n")

    found = sort_inputs([str(project)])

    assert sorted(found["source"].values()) == [
        "project/data/d.csv",
        "project/scripts/config.py",
        "project/scripts/util/io.py",
    ]
    assert found["data"] == ["project/data/d.csv"]
    source = tmp_path / "source"
    build.copy_into(list(found["source"]), str(source), dest=found["source"])
    assert (source / "project" / "scripts" / "util" / "io.py").read_text() == "y = 2\n"
    assert (source / "project" / "data" / "d.csv").read_text() == "a\n1\n"


def test_copying_again_removes_only_what_is_no_longer_given(tmp_path):
    src = tmp_path / "src"
    (src / "util").mkdir(parents=True)
    (src / "a.py").write_text("a\n")
    (src / "util" / "b.py").write_text("b\n")
    out = tmp_path / "source"
    build.copy_into(
        [str(src / "a.py"), str(src / "util" / "b.py")],
        str(out),
        dest={str(src / "util" / "b.py"): "util/b.py"},
    )
    build.copy_into([str(src / "a.py")], str(out))
    assert sorted(os.listdir(out)) == ["a.py"]
