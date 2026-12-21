"""Session folders: save/load round trips, moving, atomic writes, project YAML (#336)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import TextItem, make_pfm_settings
from penpath.core.project import load_yaml, save_yaml
from penpath.core.resolve import build_project
from penpath.core.session import (
    Session,
    SessionError,
    SessionLoadError,
    convert_command,
    create_session,
    export_project,
    import_project,
    load_session,
    save_session,
)
from penpath.core.session.store import SESSION_FORMAT_VERSION, session_json

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"


def _draw(session: Session, seed: int, **kwargs: object) -> str:
    """Apply a draw step with a stipple seed; return its id."""
    project = session.active.draft()
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
    return session.apply("draw", project, {"seed": seed}, **kwargs).id  # type: ignore[arg-type]


def _tree(folder: Path) -> Session:
    """A session with two branches, a group, a pin, a note and a palette node."""
    session = create_session(folder, CIRCLE)
    a = _draw(session, 1, label="stipple 1")
    group = session.new_group("seeds")
    for seed in (2, 3):
        session.checkout(a)
        _draw(session, seed, group=group.id)
    session.checkout("n1")
    palette = build_project(session.root.draft().image.path, palette="stabilo_88")
    b = session.apply("draw", palette, {"palette": "stabilo_88"}, label="colour").id
    session.pin(b)
    session.set_note(a, "light")
    session.set_status(a, "ready")
    session.checkout("n3")
    return session


def _same(left: Session, right: Session) -> None:
    """Two sessions hold the same tree, details and projects."""
    assert [n.id for n in left] == [n.id for n in right]
    for one, two in zip(left, right, strict=True):
        assert (one.parent, one.kind, one.params, one.label, one.note) == (
            two.parent,
            two.kind,
            two.params,
            two.label,
            two.note,
        )
        assert (one.pinned, one.group, one.status, one.created) == (
            two.pinned,
            two.group,
            two.status,
            two.created,
        )
        assert one.project is not None and two.project is not None
        assert one.project.model_dump() == two.project.model_dump()
        assert one.project.palette_name == two.project.palette_name
    assert left.active_id == right.active_id
    assert [(g.id, g.name, g.resolved) for g in left.groups] == [
        (g.id, g.name, g.resolved) for g in right.groups
    ]


def test_create_session_makes_the_folder_and_copies_the_photo(tmp_path: Path) -> None:
    """A new session has its folders, a photo copy, session.json and project.yaml."""
    folder = tmp_path / "circle.penpath"
    session = create_session(folder, CIRCLE)

    for name in ("source", "assets", "cache", "exports"):
        assert (folder / name).is_dir()
    copy = folder / "source" / "circle.png"
    assert copy.read_bytes() == CIRCLE.read_bytes()
    assert session.root.draft().image.path == copy.resolve()
    assert session.root.kind == "open"
    assert (folder / "session.json").is_file()
    assert load_yaml(folder / "project.yaml").image.path == copy.resolve()


def test_create_session_keeps_given_settings_with_the_copy(tmp_path: Path) -> None:
    """Starting settings are kept; only the photo path moves to the copy."""
    start = build_project(CIRCLE, pfm="stipple", paper="a5")
    session = create_session(tmp_path / "s", CIRCLE, start)

    root = session.root.draft()
    assert root.pfm.pfm_type == "stipple"
    assert root.paper.name == start.paper.name
    assert root.image.path.parent == (tmp_path / "s" / "source").resolve()


def test_create_session_refuses_a_used_folder_and_a_missing_photo(tmp_path: Path) -> None:
    """Never write into a folder with files; a missing photo is an error."""
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "x.txt").write_text("x")
    with pytest.raises(SessionError, match="not empty"):
        create_session(tmp_path / "used", CIRCLE)
    with pytest.raises(FileNotFoundError):
        create_session(tmp_path / "new", tmp_path / "missing.png")


def test_round_trip_keeps_everything(tmp_path: Path) -> None:
    """Saving and loading gives back the same tree, details, groups and projects."""
    folder = tmp_path / "s"
    session = _tree(folder)
    save_session(session, folder)

    loaded = load_session(folder)
    assert loaded.problems == []
    _same(session, loaded.session)
    # ids are not reused after loading
    assert _draw(loaded.session, 9) == "n6"


def test_redo_history_survives_a_reload(tmp_path: Path) -> None:
    """The last-used child is saved, so redo goes the same way after loading."""
    folder = tmp_path / "s"
    session = _tree(folder)
    session.checkout("n4")
    session.checkout("n1")
    save_session(session, folder)

    restored = load_session(folder).session
    assert restored.redo().id == "n2"  # type: ignore[union-attr]
    assert restored.redo().id == "n4"  # type: ignore[union-attr]


def test_moved_folder_still_loads(tmp_path: Path) -> None:
    """Paths inside the folder are relative, so the session can be moved."""
    folder = tmp_path / "s"
    save_session(_tree(folder), folder)
    assert "{session}/source/circle.png" in (folder / "session.json").read_text()

    moved = tmp_path / "elsewhere" / "s"
    shutil.move(folder, moved)
    loaded = load_session(moved)

    assert loaded.problems == []
    for node in loaded.session:
        assert node.project is not None
        assert node.project.image.path == (moved / "source" / "circle.png").resolve()


def test_project_yaml_is_the_active_node(tmp_path: Path) -> None:
    """project.yaml follows the active node and loads with the CLI's loader."""
    folder = tmp_path / "s"
    session = _tree(folder)
    session.checkout("n5")
    save_session(session, folder)

    project = load_yaml(folder / "project.yaml")
    assert project.model_dump() == session.node("n5").draft().model_dump()


def test_failed_save_keeps_the_previous_file(tmp_path: Path) -> None:
    """A save that fails leaves the last good session.json and no temp files."""
    folder = tmp_path / "s"
    session = create_session(folder, CIRCLE)
    before = (folder / "session.json").read_text()
    session.apply("draw", session.root.draft(), {"bad": object()})

    with pytest.raises(SessionError, match="JSON"):
        save_session(session, folder)
    assert (folder / "session.json").read_text() == before
    assert not list(folder.glob(".*tmp"))


def test_invalid_snapshot_reports_the_node_and_key(tmp_path: Path) -> None:
    """A node that no longer validates loads as invalid; the others are fine."""
    folder = tmp_path / "s"
    save_session(_tree(folder), folder)
    data = json.loads((folder / "session.json").read_text())
    node = next(n for n in data["nodes"] if n["id"] == "n4")
    node["project"]["pfm"]["settings"]["seed"] = "not a number"
    (folder / "session.json").write_text(json.dumps(data))

    loaded = load_session(folder)
    [problem] = loaded.problems
    assert problem.node_id == "n4"
    assert any("seed" in key for key in problem.keys)
    broken = loaded.session.node("n4")
    assert broken.project is None
    assert broken.status == "invalid"
    assert "seed" in (broken.problem or "")
    with pytest.raises(SessionError, match="no valid project"):
        broken.draft()
    assert loaded.session.diff("n4") == []
    assert all(n.project is not None for n in loaded.session if n.id != "n4")

    # Saving keeps the broken snapshot as it was, so a fix can bring it back.
    save_session(loaded.session, folder)
    again = json.loads((folder / "session.json").read_text())
    kept = next(n for n in again["nodes"] if n["id"] == "n4")
    assert kept["project"]["pfm"]["settings"]["seed"] == "not a number"
    kept["project"]["pfm"]["settings"]["seed"] = 7
    (folder / "session.json").write_text(json.dumps(again))
    fixed = load_session(folder)
    assert fixed.problems == []
    assert fixed.session.node("n4").status == "new"


def test_missing_photo_marks_nodes_invalid_not_the_session(tmp_path: Path) -> None:
    """A deleted source photo is reported per node; the tree still loads."""
    folder = tmp_path / "s"
    save_session(_tree(folder), folder)
    (folder / "source" / "circle.png").unlink()

    loaded = load_session(folder)
    assert len(loaded.problems) == len(loaded.session)
    assert all("image.path" in p.keys for p in loaded.problems)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("{nope", "not valid JSON"),
        ('{"format": "other"}', "not a penpath session"),
        (
            json.dumps({"format": "penpath-session", "version": SESSION_FORMAT_VERSION + 1}),
            "update penpath",
        ),
        (json.dumps({"format": "penpath-session", "version": 1}), "damaged"),
    ],
)
def test_unreadable_session_files(tmp_path: Path, text: str, match: str) -> None:
    """Broken, foreign or newer files are refused with a clear reason."""
    (tmp_path / "session.json").write_text(text)
    with pytest.raises(SessionLoadError, match=match):
        load_session(tmp_path)


def test_damaged_tree_is_refused(tmp_path: Path) -> None:
    """A node before its parent is a damaged file, not a silent reorder."""
    folder = tmp_path / "s"
    save_session(_tree(folder), folder)
    data = json.loads((folder / "session.json").read_text())
    data["nodes"].reverse()
    (folder / "session.json").write_text(json.dumps(data))

    with pytest.raises(SessionLoadError, match="damaged"):
        load_session(folder)


def test_missing_folder_is_a_load_error(tmp_path: Path) -> None:
    """No session.json: SessionLoadError."""
    with pytest.raises(SessionLoadError, match="cannot read"):
        load_session(tmp_path / "none")


def test_session_json_is_stable(tmp_path: Path) -> None:
    """Saving twice writes the same text (no reordering, no timestamps added)."""
    folder = tmp_path / "s"
    session = _tree(folder)
    assert session_json(session, folder) == session_json(session, folder)
    data = json.loads(session_json(session, folder))
    assert data["version"] == SESSION_FORMAT_VERSION
    assert [n["id"] for n in data["nodes"]] == [n.id for n in session]


def test_export_project_writes_yaml_and_command(tmp_path: Path) -> None:
    """A node exports as project YAML plus the command that reproduces it."""
    folder = tmp_path / "s"
    session = _tree(folder)
    out = tmp_path / "my exports" / "pick.yaml"

    command = export_project(session, "n3", out, svg=tmp_path / "pick.svg")

    assert load_yaml(out).model_dump() == session.node("n3").draft().model_dump()
    assert command == convert_command(out, tmp_path / "pick.svg")
    assert command.startswith("penpath convert --project ")
    quoted = f'"{out}"' if os.name == "nt" else f"'{out}'"
    assert quoted in command  # the folder name has a space


def test_convert_command_without_svg() -> None:
    """Without an SVG the project's own output path is used."""
    assert convert_command(Path("p.yaml")) == "penpath convert --project p.yaml"


def test_import_project_makes_a_chain(tmp_path: Path) -> None:
    """A project YAML becomes open -> image -> draw -> finish, ending at the file's project."""
    project = build_project(
        CIRCLE, pfm="stipple", paper="a5", filters=["clahe"], palette="stabilo_88"
    )
    project.text = [TextItem(text="Hola")]
    path = tmp_path / "in.yaml"
    save_yaml(project, path)

    session = import_project(path, tmp_path / "s")

    assert [n.kind for n in session.path(session.active_id)] == ["open", "image", "draw", "finish"]
    final = session.active.draft()
    expected = load_yaml(path)
    assert final.image.path == (tmp_path / "s" / "source" / "circle.png").resolve()
    final_data = final.model_dump(mode="json")
    expected_data = expected.model_dump(mode="json")
    final_data["image"].pop("path")
    expected_data["image"].pop("path")
    # The file's style had no seed; the session fixes one so the steps stay the same (#408).
    assert expected_data["pfm"]["settings"]["seed"] is None
    assert final_data["pfm"]["settings"].pop("seed") is not None
    expected_data["pfm"]["settings"].pop("seed")
    assert final_data == expected_data
    assert final.palette_name == expected.palette_name == "stabilo_88"
    assert load_session(tmp_path / "s").session.active_id == session.active_id


def test_import_skips_steps_that_change_nothing(tmp_path: Path) -> None:
    """A project with only a different style becomes open -> draw."""
    project = build_project(CIRCLE, pfm="stipple")
    path = tmp_path / "in.yaml"
    save_yaml(project, path)

    session = import_project(path, tmp_path / "s")

    assert [n.kind for n in session.path(session.active_id)] == ["open", "draw"]
