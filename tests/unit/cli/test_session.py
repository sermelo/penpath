"""``penpath session`` new/add/vary/tree/export (#351)."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest
from click.testing import CliRunner

from penpath.cli.commands.session import parse_axis, parse_range, parse_sets
from penpath.cli.main import main
from penpath.core.session import StageCache, load_session, stage_keys
from penpath.core.session.recovery import LOCK_FILE

CIRCLE = Path(__file__).resolve().parents[2] / "fixtures" / "images" / "reference" / "circle.png"


def run(*args: str) -> str:
    result = CliRunner().invoke(main, ["session", *args])
    assert result.exit_code == 0, result.output
    return result.output


def fails(*args: str) -> str:
    result = CliRunner().invoke(main, ["session", *args])
    assert result.exit_code != 0
    return result.output


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "circle.penpath"
    run("new", str(CIRCLE), str(folder))
    return folder


def write_lock(folder: Path, pid: int) -> None:
    info = {"pid": pid, "host": socket.gethostname(), "since": "now", "version": "0"}
    (folder / LOCK_FILE).write_text(json.dumps(info), encoding="utf-8")


# -- parsing ------------------------------------------------------------------------


def test_values_are_read_as_yaml() -> None:
    values = parse_sets(("a=1", "b=0.5", "c=true", "d=[1, 2]", "pfm=flow_hatch:soft", "e=text"))
    assert values == {
        "a": 1,
        "b": 0.5,
        "c": True,
        "d": [1, 2],
        "pfm": "flow_hatch:soft",
        "e": "text",
    }


def test_axes_split_on_commas_and_keep_lists() -> None:
    assert parse_axis("pfm.settings.seed=1,2,3").values == (1, 2, 3)
    assert parse_axis("pfm=stipple,flow_hatch:soft").values == ("stipple", "flow_hatch:soft")
    assert parse_axis("x=[1, 2],[3, 4]").values == ([1, 2], [3, 4])
    assert parse_range("pfm.settings.spacing=0.5:1.5:3").values == (0.5, 1.0, 1.5)
    assert parse_range("pfm.settings.seed=1:3:3").values == (1, 2, 3)


@pytest.mark.parametrize("text", ["noequals", "=1"])
def test_bad_set_is_refused(text: str) -> None:
    with pytest.raises(Exception, match="KEY=VALUE"):
        parse_sets((text,))


def test_bad_range_is_refused() -> None:
    with pytest.raises(Exception, match="START:STOP:COUNT"):
        parse_range("a=1:2")


# -- new / add / vary / tree --------------------------------------------------------


def test_new_defaults_to_the_photo_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert "root n1" in run("new", str(CIRCLE))
    session = load_session(tmp_path / "circle.penpath").session
    assert session.root.label == "circle.png"
    assert (tmp_path / "circle.penpath" / "source" / "circle.png").is_file()
    assert "not empty" in fails("new", str(CIRCLE))


def test_add_draw_makes_an_active_child(folder: Path) -> None:
    out = run("add", str(folder), "draw", "--set", "pfm=stipple", "--set", "paper.margin_mm=5")
    assert out.startswith("n2: stipple, margin_mm=5 (under n1)")
    session = load_session(folder).session
    node = session.node("n2")
    assert session.active_id == "n2"
    assert node.kind == "draw"
    assert node.project is not None
    assert node.project.pfm.pfm_type == "stipple"
    assert node.project.paper.margin_mm == 5
    assert node.params == {"set": {"pfm": "stipple", "paper.margin_mm": 5}}


def test_add_at_another_node_with_a_label(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    run("add", str(folder), "image", "--set", "image.dpi=150", "--at", "n1", "--label", "dpi")
    session = load_session(folder).session
    assert session.node("n3").parent == "n1"
    assert session.node("n3").label == "dpi"
    assert session.node("n3").kind == "image"


def test_add_refuses_unknown_keys_and_nodes(folder: Path) -> None:
    assert "unknown key" in fails("add", str(folder), "draw", "--set", "pfm.settings.nope=1")
    assert "no node" in fails("add", str(folder), "draw", "--set", "pfm=stipple", "--at", "n9")
    assert len(load_session(folder).session) == 1


def test_add_denoise_stores_an_asset(folder: Path) -> None:
    assert run("add", str(folder), "denoise", "--strength", "0.5").startswith("n2: denoise")
    node = load_session(folder).session.node("n2")
    assert node.project is not None
    assert node.project.image.path.parent == (folder / "assets").resolve()
    assert node.params["strength"] == 0.5


def test_vary_makes_a_group_and_keeps_the_active_node(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    out = run(
        "vary",
        str(folder),
        "draw",
        "--set",
        "pfm.settings.seed=1,2",
        "--range",
        "pfm.settings.dot_density=1:2:2",
        "--name",
        "sweep",
    )
    assert out.startswith("g1 (sweep): 4 variants under n2")
    session = load_session(folder).session
    assert session.active_id == "n2"
    assert [n.id for n in session.members("g1")] == ["n3", "n4", "n5", "n6"]


def test_vary_above_the_cap_needs_yes(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    out = fails("vary", str(folder), "draw", "--range", "pfm.settings.seed=1:13:13")
    assert "--yes" in out
    assert len(load_session(folder).session) == 2
    run("vary", str(folder), "draw", "--range", "pfm.settings.seed=1:13:13", "--yes")
    assert len(load_session(folder).session) == 15


def test_vary_needs_an_axis(folder: Path) -> None:
    assert "at least one" in fails("vary", str(folder), "draw")


def test_tree_text_and_json(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    run("vary", str(folder), "draw", "--set", "pfm.settings.seed=1,2", "--name", "seeds")
    text = run("tree", str(folder))
    assert text.splitlines()[0] == "n1 open: circle.png  [new]"
    assert "└─ n2 draw: stipple  [new, active]" in text
    assert "n4 draw: seed=2  [new, g1 seeds]" in text
    data = json.loads(run("tree", str(folder), "--json"))
    assert data["active"] == "n2"
    assert data["groups"] == [
        {"id": "g1", "name": "seeds", "resolved": False, "members": ["n3", "n4"]}
    ]
    assert [n["id"] for n in data["nodes"]] == ["n1", "n2", "n3", "n4"]
    assert data["nodes"][1]["parent"] == "n1"


def test_tree_lists_steps_that_no_longer_load(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    path = folder / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["nodes"][1]["project"]["pfm"]["settings"]["seed"] = "not a number"
    path.write_text(json.dumps(data), encoding="utf-8")
    text = run("tree", str(folder))
    assert "does not load: pfm.settings.seed" in text
    # A write keeps the step as saved.
    run("add", str(folder), "draw", "--set", "pfm=stipple", "--at", "n1")
    node = json.loads(run("tree", str(folder), "--json"))["nodes"][1]
    assert node["status"] == "invalid"
    assert node["problem"]["keys"] == ["pfm.settings.seed"]


# -- open sessions ------------------------------------------------------------------


def test_a_session_open_elsewhere_is_not_written(folder: Path) -> None:
    write_lock(folder, os.getppid())  # a live process that is not this one
    out = fails("add", str(folder), "draw", "--set", "pfm=stipple")
    assert "open in another penpath" in out
    assert len(load_session(folder).session) == 1
    run("add", str(folder), "draw", "--set", "pfm=stipple", "--force")
    assert len(load_session(folder).session) == 2
    assert (folder / LOCK_FILE).is_file()  # the other window's mark stays


def test_a_crashed_mark_is_kept_for_recovery(folder: Path) -> None:
    write_lock(folder, 2**22 + 12345)  # no such process
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    assert (folder / LOCK_FILE).is_file()


def test_no_mark_is_left_behind(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    assert not (folder / LOCK_FILE).exists()


# -- export -------------------------------------------------------------------------


def test_export_makes_the_drawing_into_the_cache(folder: Path, tmp_path: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple", "--label", "dots")
    out_dir = tmp_path / "out"
    out = run(
        "export", str(folder), "n2", "--svg", "--project", "-o", str(out_dir), "--no-vpype", "-q"
    )
    assert f"Wrote {out_dir / 'dots.svg'}" in out
    assert "Reproduce with: penpath convert --project" in out
    assert (out_dir / "dots.svg").is_file()
    assert (out_dir / "dots.yaml").is_file()
    session = load_session(folder).session
    node = session.node("n2")
    assert node.status == "ready"
    assert node.project is not None
    keys = stage_keys(node.project, draft=False, use_vpype=False)
    cache = StageCache(folder / "cache")
    assert keys.svg in cache  # the GUI's queue finds it under the same key
    # Again: the cached drawing is used, the files are in the way.
    assert "already in" in fails("export", str(folder), "n2", "-o", str(out_dir), "--no-vpype")
    run("export", str(folder), "n2", "-o", str(out_dir), "--no-vpype", "--overwrite", "-q")


def test_export_gcode_prints_the_plot_numbers(folder: Path) -> None:
    run("add", str(folder), "draw", "--set", "pfm=stipple", "--label", "dots")
    out = run("export", str(folder), "n2", "--gcode", "generic", "--no-vpype", "-q")
    assert (folder / "exports" / "dots.gcode").is_file()
    assert not (folder / "exports" / "dots.svg").exists()
    assert "on generic" in out


def test_export_refuses_unknown_nodes_and_profiles(folder: Path) -> None:
    assert "no node" in fails("export", str(folder), "n9")
    run("add", str(folder), "draw", "--set", "pfm=stipple")
    assert "nope" in fails("export", str(folder), "n2", "--gcode", "nope", "--no-vpype", "-q")


# -- clean (#377) ---------------------------------------------------------------------


def _fill_cache(folder: Path) -> tuple[StageCache, str]:
    """Three 1000-byte results: an old one of a deleted node, a newer one, the root's."""
    session = load_session(folder).session
    cache = StageCache(folder / "cache")
    cache.put("svg", "old", b"x" * 1000, suffix=".svg", node="gone1")
    cache.put("svg", "new", b"x" * 1000, suffix=".svg", node="gone2")
    cache.put("svg", "root", b"x" * 1000, suffix=".svg", node=session.active_id)
    return cache, session.active_id


def test_clean_to_a_limit_removes_the_oldest_first(folder: Path) -> None:
    _fill_cache(folder)
    out = run("clean", str(folder), "--limit", "2500")
    assert "Removed 1 cached results" in out
    cache = StageCache(folder / "cache")
    assert "old" not in cache and "new" in cache and "root" in cache


def test_clean_all_keeps_the_active_step(folder: Path) -> None:
    _fill_cache(folder)
    assert "2.0 kB can be freed" in run("clean", str(folder), "--dry-run")
    assert len(StageCache(folder / "cache")) == 3  # a dry run removes nothing
    run("clean", str(folder), "--all")
    cache = StageCache(folder / "cache")
    assert list(cache._entries) == ["root"]
    assert sorted(p.name for p in (folder / "cache" / "svg").iterdir()) == ["root.svg"]


def test_clean_default_limit_keeps_a_small_cache(folder: Path) -> None:
    _fill_cache(folder)
    assert "Removed 0 cached results" in run("clean", str(folder))
    assert len(StageCache(folder / "cache")) == 3


def test_clean_refuses_bad_sizes_and_open_sessions(folder: Path) -> None:
    assert "not a size" in fails("clean", str(folder), "--limit", "lots")
    assert "don't go together" in fails("clean", str(folder), "--all", "--limit", "1G")
    write_lock(folder, os.getppid())
    assert "open in another penpath" in fails("clean", str(folder), "--all")
    run("clean", str(folder), "--all", "--force")
