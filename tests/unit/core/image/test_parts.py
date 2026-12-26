"""Suggested parts of a photo (#469); no network, no onnxruntime needed."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.cancel import Cancelled, cancel_scope
from penpath.core.image import parts as parts_module
from penpath.core.image.parts import part_mask, parts_overview, share_out, suggest_parts
from penpath.core.project import load_yaml, save_yaml
from penpath.core.resolve import build_project

SIZE = (200, 100)


def _area(left: int, top: int, right: int, bottom: int) -> np.ndarray:
    mask = np.zeros((SIZE[1], SIZE[0]), dtype=bool)
    mask[top:bottom, left:right] = True
    return mask


class _Session:
    """Encoder, or a decoder that answers with the left or right half under the point."""

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        if "image" in feeds:
            return [np.zeros((1, 256, 64, 64), dtype=np.float32)]
        height, width = (int(v) for v in feeds["orig_im_size"])
        left = feeds["point_coords"][0, 0, 0] < 512
        logits = np.full((4, height, width), -9.0, dtype=np.float32)
        logits[1, :, slice(0, width // 2) if left else slice(width // 2, width)] = 9.0
        logits[2] = 9.0  # the whole photo: not a part
        logits[3, : height // 2] = 9.0  # a poor answer
        return [logits[None], np.array([[0.9, 0.95, 0.99, 0.3]], dtype=np.float32), logits]


@pytest.fixture
def fake_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parts_module, "model_path", lambda model, **_k: Path(model.name))
    monkeypatch.setattr(parts_module, "onnx_session", lambda _path, _purpose: _Session())


def _photo(tmp_path: Path) -> Path:
    """Blue over orange: two areas of one colour."""
    pixels = np.zeros((SIZE[1], SIZE[0], 3), dtype=np.uint8)
    pixels[:60] = (70, 120, 220)
    pixels[60:] = (220, 130, 40)
    path = tmp_path / "photo.png"
    Image.fromarray(pixels).save(path)
    return path


def test_small_masks_lie_on_top_and_parts_are_numbered_by_size() -> None:
    wall, window = _area(0, 0, 200, 100), _area(20, 20, 60, 60)
    parts = share_out([window, wall], wall.shape)
    assert (parts == 2).sum() == window.sum()
    assert parts[40, 40] == 2
    assert parts[90, 190] == 1


def test_an_uncovered_strip_goes_to_the_nearest_part() -> None:
    parts = share_out([_area(0, 0, 118, 100), _area(122, 0, 200, 100)], (100, 200))
    assert np.unique(parts).tolist() == [1, 2]
    assert parts[50, 118] == 1
    assert parts[50, 121] == 2


def test_a_wide_uncovered_area_is_a_part() -> None:
    parts = share_out([_area(0, 0, 120, 100)], (100, 200))
    assert np.unique(parts).tolist() == [1, 2]
    assert (parts[:, 130:] == 2).all()


def test_crumbs_and_tiny_parts_are_given_away() -> None:
    left = _area(0, 0, 100, 100) | _area(150, 50, 153, 53)
    parts = share_out([left, _area(100, 0, 200, 100) & ~left, _area(10, 10, 15, 15)], (100, 200))
    assert np.unique(parts).tolist() == [1, 2]
    assert parts[51, 151] == parts[51, 170]


def test_no_masks_give_one_part() -> None:
    assert (share_out([], (100, 200)) == 1).all()


@pytest.mark.usefixtures("fake_models")
def test_objects_keeps_good_answers_once_each() -> None:
    seen: list[tuple[int, int]] = []
    parts = suggest_parts(
        Image.new("RGB", (800, 400)),
        grid=4,
        on_point=lambda done, total: seen.append((done, total)),
    )
    assert parts.shape == (400, 800)
    assert np.unique(parts).tolist() == [1, 2]
    assert len(np.unique(parts[:, :395])) == 1
    assert len(np.unique(parts[:, 405:])) == 1
    assert seen[-1] == (8, 8)


@pytest.mark.usefixtures("fake_models")
def test_looking_for_parts_can_be_cancelled() -> None:
    class Stop:
        def cancelled(self) -> bool:
            return True

    with cancel_scope(Stop()), pytest.raises(Cancelled):  # type: ignore[arg-type]
        suggest_parts(Image.new("RGB", SIZE), grid=4)


def test_colour_needs_no_model(tmp_path: Path) -> None:
    parts = suggest_parts(Image.open(_photo(tmp_path)), method="colour")
    assert np.unique(parts).tolist() == [1, 2]
    assert (parts[:55] == 1).all()
    assert (parts[65:] == 2).all()


def test_own_regions_are_kept_exactly_and_come_first(tmp_path: Path) -> None:
    first, second = _area(50, 30, 90, 80), _area(80, 30, 120, 80)
    parts = suggest_parts(Image.open(_photo(tmp_path)), method="colour", own=[first, second])
    assert ((parts == 1) == first).all()
    assert ((parts == 2) == (second & ~first)).all()
    assert np.unique(parts).tolist() == [1, 2, 3, 4]


def test_no_ring_is_left_round_an_own_region(tmp_path: Path) -> None:
    """The region covers the blue area but for a strip of 2 px: that joins the orange one."""
    own = _area(0, 0, 200, 58)
    parts = suggest_parts(Image.open(_photo(tmp_path)), method="colour", own=[own])
    assert set(np.unique(parts)) == {1, 2}
    assert np.array_equal(parts == 1, own)


def test_a_suggestion_hidden_by_an_own_region_leaves_no_gap(tmp_path: Path) -> None:
    own = [_area(0, 50, 200, 100)]
    parts = suggest_parts(Image.open(_photo(tmp_path)), method="colour", own=own)
    assert np.unique(parts).tolist() == [1, 2]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"grid": 1}, "grid must be"),
        ({"method": "magic"}, "method must be"),
        ({"own": [np.ones((5, 5), dtype=bool)]}, "own region 1 is not the photo's size"),
        ({"own": [np.zeros((100, 200), dtype=bool)]}, "own region 1 is empty"),
    ],
)
def test_bad_options_are_named(options: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        suggest_parts(Image.new("RGB", SIZE), **options)  # type: ignore[arg-type]


def test_mask_and_overview_pictures() -> None:
    parts = np.ones((100, 200), dtype=np.int32)
    parts[:, 100:150] = 2
    parts[:, 150:] = 3
    mask = np.asarray(part_mask(parts, 2, 3))
    assert (mask[:, 100:] == 255).all()
    assert not mask[:, :100].any()
    overview = np.asarray(parts_overview(Image.new("L", SIZE, 128), parts)).astype(int)
    assert overview.shape == (100, 200, 3)
    assert np.abs(overview[5, 5] - overview[5, 105]).max() > 40


def test_cli_writes_masks_and_layers_a_project_can_use(tmp_path: Path) -> None:
    photo, folder = _photo(tmp_path), tmp_path / "out"
    own = tmp_path / "own.png"
    Image.fromarray(_area(50, 30, 90, 80)).save(own)
    args = ["parts", str(photo), "--method", "colour", "--mask", str(own), "-o", str(folder)]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    names = ["layers.yaml", "overview.png", "part_01.png", "part_02.png", "part_03.png"]
    assert sorted(path.name for path in folder.iterdir()) == names

    project = tmp_path / "project.yaml"
    save_yaml(build_project(photo, pfm="hatch"), project)
    section = (folder / "layers.yaml").read_text(encoding="utf-8")
    project.write_text(project.read_text(encoding="utf-8") + "\n" + section, encoding="utf-8")
    layers = load_yaml(project).layers
    assert [layer.name for layer in layers] == ["part 1", "part 2", "part 3"]
    assert layers[0].masks == [str(folder / "part_01.png")]


def test_cli_replaces_old_parts_only_with_force(tmp_path: Path) -> None:
    photo, folder = _photo(tmp_path), tmp_path / "photo_parts"
    folder.mkdir()
    for name in ("part_09.png", "notes.txt"):
        (folder / name).write_text("mine")
    args = ["parts", str(photo), "--method", "colour"]
    refused = CliRunner().invoke(main, args)
    assert refused.exit_code != 0
    assert "--force" in refused.output
    assert (folder / "part_09.png").exists()
    assert CliRunner().invoke(main, [*args, "--force"]).exit_code == 0
    assert not (folder / "part_09.png").exists()
    assert (folder / "notes.txt").read_text() == "mine"


def test_cli_names_an_empty_own_region(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    Image.new("L", SIZE).save(empty)
    args = ["parts", str(_photo(tmp_path)), "--method", "colour", "--mask", str(empty)]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 2
    assert "own region 1 is empty" in result.output


def test_cli_advises_groups_and_styles(tmp_path: Path) -> None:
    """The flat blue half is a backdrop; a region of one's own is not joined to anything."""
    photo, folder = _photo(tmp_path), tmp_path / "out"
    own = tmp_path / "own.png"
    Image.fromarray(_area(0, 0, 60, 60)).save(own)
    args = ["parts", str(photo), "--method", "colour", "--mask", str(own), "-o", str(folder)]
    result = CliRunner().invoke(main, [*args, "--advise"])
    assert result.exit_code == 0, result.output
    assert "layers suggested" in result.output
    section = (folder / "layers.yaml").read_text(encoding="utf-8")
    project = tmp_path / "project.yaml"
    save_yaml(build_project(photo, pfm="hatch"), project)
    project.write_text(project.read_text(encoding="utf-8") + "\n" + section, encoding="utf-8")
    layers = load_yaml(project).layers
    assert sum(len(layer.masks) for layer in layers) == 3
    assert layers[0].masks == [str(folder / "part_01.png")]
