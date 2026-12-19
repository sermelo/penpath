"""Open-locks, crash detection, recovery folders, Save as, upgrades and repairs (#346)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from penpath import __version__
from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import make_pfm_settings
from penpath.core.session import Session, SessionError, StageCache, create_session, save_session
from penpath.core.session.recovery import (
    LOCK_FILE,
    crashed,
    is_recovery_folder,
    last_valid,
    lock,
    lock_info,
    new_recovery_folder,
    open_elsewhere,
    pid_alive,
    raw_value,
    recoverable,
    recovery_root,
    repair_node,
    unfinished,
    unlock,
)
from penpath.core.session.store import copy_session, load_session

CIRCLE = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference" / "circle.png"


@pytest.fixture(autouse=True)
def recovery_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "recovery"
    monkeypatch.setenv("PENPATH_RECOVERY_DIR", str(root))
    return root


def _draw(session: Session, seed: int) -> str:
    project = session.active.draft()
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
    return session.apply("draw", project, {"seed": seed}, label=f"seed {seed}").id


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def _write_lock(folder: Path, pid: int, host: str | None = None) -> None:
    info = {"pid": pid, "host": host or socket.gethostname(), "since": "x", "version": "0"}
    (folder / LOCK_FILE).write_text(json.dumps(info), encoding="utf-8")


def test_lock_unlock_and_crash_detection(tmp_path: Path) -> None:
    folder = tmp_path / "s.penpath"
    create_session(folder, CIRCLE)
    assert lock_info(folder) is None and not crashed(folder)
    lock(folder)
    info = lock_info(folder)
    assert info is not None and info.pid == os.getpid() and info.version == __version__
    assert not crashed(folder) and open_elsewhere(folder) is None
    unlock(folder)
    assert not (folder / LOCK_FILE).exists()

    _write_lock(folder, _dead_pid())
    assert crashed(folder) and open_elsewhere(folder) is None
    assert recoverable([folder]) == [folder]
    unlock(folder)  # another process's mark: left alone
    assert (folder / LOCK_FILE).exists()

    _write_lock(folder, os.getppid())  # alive: open in another window
    assert not crashed(folder) and open_elsewhere(folder) is not None
    _write_lock(folder, 1, host="another-machine")
    assert not crashed(folder) and open_elsewhere(folder) is not None
    (folder / LOCK_FILE).write_text("{broken", encoding="utf-8")
    assert lock_info(folder) is None and not crashed(folder)
    assert pid_alive(os.getpid()) and not pid_alive(0)


def test_recovery_folders_of_unsaved_sessions(tmp_path: Path, recovery_dir: Path) -> None:
    assert recovery_root() == recovery_dir
    session = Session(create_session(tmp_path / "x.penpath", CIRCLE).root.draft(), label="owl.jpg")
    _draw(session, 1)
    folder = new_recovery_folder(session)
    assert folder.parent == recovery_dir and folder.name.startswith("owl-")
    assert is_recovery_folder(folder) and not is_recovery_folder(tmp_path / "x.penpath")
    assert len(load_session(folder).session) == 2
    lock(folder)
    assert recoverable() == []  # this process: still open
    _write_lock(folder, _dead_pid())
    assert recoverable() == [folder]


def test_copy_session_takes_the_whole_tree_and_its_pictures(tmp_path: Path) -> None:
    session = Session(create_session(tmp_path / "x.penpath", CIRCLE).root.draft())
    photo = tmp_path / "outside.png"
    photo.write_bytes(CIRCLE.read_bytes())
    project = session.root.draft()
    session = Session(
        project.model_copy(update={"image": project.image.model_copy(update={"path": photo})})
    )
    _draw(session, 1)
    _draw(session, 2)
    saved = copy_session(session, tmp_path / "new.penpath")
    assert len(saved.session) == 3 and saved.session.active.label == "seed 2"
    copied = tmp_path / "new.penpath" / "source" / "outside.png"
    assert copied.is_file()
    assert all(Path(n.project.image.path) == copied.resolve() for n in saved.session if n.project)
    text = (tmp_path / "new.penpath" / "session.json").read_text(encoding="utf-8")
    assert str(tmp_path / "outside.png") not in text and "{session}/source/outside.png" in text  # ruff: ignore[possibly-missing-f-string-prefix]
    assert (tmp_path / "new.penpath" / "project.yaml").is_file()

    # Save as again, from the saved folder: source/ and assets/ come along, not cache/.
    asset = tmp_path / "new.penpath" / "assets" / "a.png"
    asset.write_bytes(b"x")
    (tmp_path / "new.penpath" / "cache" / "big").write_bytes(b"x")
    again = copy_session(
        saved.session, tmp_path / "third.penpath", from_folder=tmp_path / "new.penpath"
    )
    third = tmp_path / "third.penpath"
    assert (third / "assets" / "a.png").is_file() and not (third / "cache" / "big").exists()
    assert all(
        Path(n.project.image.path) == (third / "source" / "outside.png").resolve()
        for n in again.session
        if n.project
    )
    with pytest.raises(SessionError, match="not empty"):
        copy_session(saved.session, third)


def test_saved_with_unfinished_and_older_results(tmp_path: Path) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    node = _draw(session, 1)
    session.set_status(node, "running")
    save_session(session, folder)
    loaded = load_session(folder)
    assert loaded.saved_with == __version__
    assert [n.id for n in unfinished(loaded.session)] == [node]

    cache = StageCache(folder / "cache")
    cache.put("svg", "old", b"<svg/>", suffix=".svg", node=node)
    cache.put("svg", "old-preview", b"png", suffix=".png", node=node)
    assert cache.older(node) is None  # made by this version
    index = json.loads((folder / "cache" / "index.json").read_text(encoding="utf-8"))
    assert index["entries"]["old"]["version"] == __version__
    index["entries"]["old"]["version"] = "0.0.1"
    index["entries"]["old-preview"]["version"] = "0.0.1"
    (folder / "cache" / "index.json").write_text(json.dumps(index), encoding="utf-8")
    cache = StageCache(folder / "cache")
    key, entry = cache.older(node) or ("", None)
    assert key == "old" and entry is not None and entry.version == "0.0.1"
    cache.put("svg", "draft", b"<svg/>", suffix=".svg", node="other", draft=True)
    assert cache.entry("draft").draft and cache.older("other") is None


def test_repair_a_step_that_no_longer_validates(tmp_path: Path) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    node = _draw(session, 1)
    save_session(session, folder)
    path = folder / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    settings = data["nodes"][1]["project"]["pfm"]["settings"]
    settings["removed_setting"] = 3
    settings["seed"] = "not a number"
    path.write_text(json.dumps(data), encoding="utf-8")

    loaded = load_session(folder)
    session = loaded.session
    keys = loaded.problems[0].keys
    assert keys == ["pfm.settings.seed"]  # the style's own key, not one per PFM union member
    assert session.node(node).project is None and session.node(node).status == "invalid"
    assert raw_value(session.node(node), "pfm.settings.removed_setting") == 3
    assert raw_value(session.node(node), "pfm.nope") is None
    assert last_valid(session, node).id == session.root_id

    with pytest.raises(SessionError, match="still not valid"):
        repair_node(session, node, drop=["pfm.settings.removed_setting"])
    fixed = repair_node(session, node, drop=keys, values={"pfm.settings.seed": 7})
    assert fixed.project is not None and fixed.parent == session.root_id
    assert fixed.label == "seed 1 (repaired)" and session.active_id == fixed.id
    assert fixed.project.pfm.settings.seed == 7  # type: ignore[union-attr]
    assert fixed.params["repaired"] == node and session.node(node).status == "invalid"
    with pytest.raises(SessionError, match="nothing to repair"):
        repair_node(session, fixed.id)


def test_a_removed_style_is_named(tmp_path: Path) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    _draw(session, 1)
    save_session(session, folder)
    data = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    data["nodes"][1]["project"]["pfm"]["pfm_type"] = "engraving"
    (folder / "session.json").write_text(json.dumps(data), encoding="utf-8")
    problem = load_session(folder).problems[0]
    assert problem.keys == ["pfm.pfm_type"]
    assert "unknown style 'engraving'" in problem.message
