"""Region layers: each part of the photo drawn in its own style (#469)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from pydantic import ValidationError
from shapely.geometry import LineString, box

from penpath.cli.main import main
from penpath.core.convert import Drawing, draw_project
from penpath.core.layers import layer_areas
from penpath.core.models import Pen, Project, StyleLayer
from penpath.core.project import ProjectLoadError, load_yaml, save_yaml
from penpath.core.resolve import build_project
from penpath.core.session import stage_keys
from penpath.core.session.jobs import big_models

WIDTH, HEIGHT = 160, 120


def _mask(path: Path, left: int, right: int) -> str:
    """Write a mask that covers the columns ``left`` to ``right``; return its path."""
    pixels = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    pixels[:, left:right] = 255
    Image.fromarray(pixels).save(path)
    return str(path)


def _project(tmp_path: Path, *layers: StyleLayer) -> Project:
    """A top-to-bottom grey ramp (the same tones in every column) with ``layers``."""
    photo = tmp_path / "ramp.png"
    ramp = np.linspace(30, 200, HEIGHT)[:, None].repeat(WIDTH, axis=1)
    Image.fromarray(ramp.astype(np.uint8)).save(photo)
    project = build_project(photo, pfm="hatch")
    project.layers = list(layers)
    return project


def _ink(drawing: Drawing, left: float, right: float) -> float:
    """Drawn length between two columns, given in mask pixels."""
    scale = drawing.working_size_px[0] / WIDTH
    area = box(left * scale, -10, right * scale, 10_000)
    return sum(
        LineString(line).intersection(area).length
        for lines in drawing.strokes_by_pen
        for line in lines
    )


def test_blank_layer_stays_paper_and_the_rest_is_unchanged(tmp_path: Path) -> None:
    plain = draw_project(_project(tmp_path))
    sky = StyleLayer(name="sky", masks=[_mask(tmp_path / "a.png", 0, 80)], blank=True)
    drawing = draw_project(_project(tmp_path, sky))
    assert _ink(drawing, 0, 78) == 0
    assert _ink(drawing, 82, WIDTH) == pytest.approx(_ink(plain, 82, WIDTH), rel=0.05)


def test_layer_draws_what_its_style_draws_there(tmp_path: Path) -> None:
    whole = _project(tmp_path)
    flow = StyleLayer.model_validate(
        {"name": "fur", "masks": [_mask(tmp_path / "a.png", 0, 80)], "pfm": "flow_hatch"}
    )
    assert flow.pfm is not None
    alone = draw_project(whole.model_copy(update={"pfm": flow.pfm}))
    drawing = draw_project(_project(tmp_path, flow))
    assert _ink(drawing, 0, 78) == pytest.approx(_ink(alone, 0, 78), rel=0.05)
    assert _ink(drawing, 82, WIDTH) == pytest.approx(_ink(draw_project(whole), 82, WIDTH), rel=0.05)


def test_density_draws_fewer_lines_in_its_layer_only(tmp_path: Path) -> None:
    plain = draw_project(_project(tmp_path))
    mask = _mask(tmp_path / "a.png", 0, 80)
    drawing = draw_project(_project(tmp_path, StyleLayer(name="far", masks=[mask], density=0.5)))
    assert 0.2 * _ink(plain, 0, 78) < _ink(drawing, 0, 78) < 0.75 * _ink(plain, 0, 78)
    assert _ink(drawing, 82, WIDTH) == pytest.approx(_ink(plain, 82, WIDTH), rel=0.05)


def test_first_layer_wins_and_masks_of_a_layer_add_up(tmp_path: Path) -> None:
    left, middle, right = (
        _mask(tmp_path / f"{a}.png", a, b) for a, b in ((0, 60), (40, 100), (90, 130))
    )
    layers = [
        StyleLayer(name="top", masks=[left], blank=True),
        StyleLayer(name="group", masks=[middle, right]),
    ]
    (top, group), rest = layer_areas(layers, (WIDTH, HEIGHT))
    assert np.flatnonzero(top[0]).tolist() == list(range(60))
    assert np.flatnonzero(group[0]).tolist() == list(range(60, 130))
    assert np.flatnonzero(rest[0]).tolist() == list(range(130, WIDTH))


def test_key_edges_leave_a_blank_layer_alone(tmp_path: Path) -> None:
    """The key layer's edges are traced on the whole photo; blank still means blank."""
    pixels = np.full((HEIGHT, WIDTH), 220, dtype=np.uint8)
    pixels[30:90, 20:60] = 20
    pixels[30:90, 100:140] = 20
    project = _project(
        tmp_path, StyleLayer(name="sky", masks=[_mask(tmp_path / "a.png", 0, 80)], blank=True)
    )
    Image.fromarray(pixels).save(project.image.path)
    project.image.key_layer = True
    drawing = draw_project(project)
    assert _ink(drawing, 0, 78) == 0
    assert drawing.pens[-1].name == "key"
    assert drawing.strokes_by_pen[-1]


def test_density_needs_a_hatch_style(tmp_path: Path) -> None:
    layer = StyleLayer.model_validate(
        {
            "name": "far",
            "masks": [_mask(tmp_path / "a.png", 0, 80)],
            "pfm": "stipple",
            "density": 0.5,
        }
    )
    with pytest.raises(ValueError, match="layer 'far': density works with the hatch"):
        draw_project(_project(tmp_path, layer))


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"blank": True, "pfm": "hatch"}, "is blank"),
        ({"blank": True, "density": 0.5}, "is blank"),
        ({"pfm": "no_such_style"}, "no_such_style"),
        ({"masks": []}, "masks"),
        ({"mask": "typo.png"}, "mask"),
    ],
)
def test_bad_layers_are_refused(values: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        StyleLayer.model_validate({"name": "sky", "masks": ["a.png"], **values})


def test_options_that_clash_with_layers_are_named(tmp_path: Path) -> None:
    project = _project(tmp_path, StyleLayer(name="sky", masks=["a.png"], blank=True))
    project.image.skin = "auto"
    project.background_pen = Pen(name="grey", width_mm=0.3)
    with pytest.raises(ValueError, match=r"'background_pen'.*'image\.skin'"):
        draw_project(project)


def test_layers_round_trip_through_a_project_file(tmp_path: Path) -> None:
    mask = _mask(tmp_path / "a.png", 0, 80)
    fur = StyleLayer.model_validate({"name": "fur", "masks": [mask], "pfm": "flow_hatch"})
    project = _project(tmp_path, fur, StyleLayer(name="sky", masks=["people"], blank=True))
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    assert load_yaml(path).layers == project.layers


def test_project_file_takes_a_style_name_and_the_cli_draws_it(tmp_path: Path) -> None:
    path = tmp_path / "project.yaml"
    save_yaml(_project(tmp_path), path)
    mask = _mask(tmp_path / "a.png", 0, 80)
    section = f"\nlayers:\n  - name: fur\n    masks: ['{mask}']\n    pfm: flow_hatch\n"
    path.write_text(path.read_text(encoding="utf-8") + section, encoding="utf-8")
    env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}
    svg = tmp_path / "cli.svg"
    args = ["convert", "--project", str(path), "-o", str(svg), "--no-vpype"]
    result = CliRunner().invoke(main, args, env=env)
    assert result.exit_code == 0, result.output
    assert "Layer 'fur': 50.0 % of the picture, flow_hatch" in result.output
    assert svg.exists()

    clash = CliRunner().invoke(main, [*args, "--palette", "stabilo_88"], env=env)
    assert clash.exit_code != 0
    assert "--palette cannot be combined with project layers" in clash.output

    path.write_text(path.read_text(encoding="utf-8").replace("flow_hatch", "nope"), "utf-8")
    with pytest.raises(ProjectLoadError, match="nope"):
        load_yaml(path)


def test_cache_key_follows_the_mask_content(tmp_path: Path) -> None:
    mask = _mask(tmp_path / "a.png", 0, 80)
    project = _project(tmp_path, StyleLayer(name="sky", masks=[mask], blank=True))
    before = stage_keys(project)
    _mask(tmp_path / "a.png", 0, 81)
    after = stage_keys(project)
    assert after.prepared == before.prepared
    assert after.drawing != before.drawing


def test_automatic_masks_count_as_a_model_job(tmp_path: Path) -> None:
    project = _project(tmp_path, StyleLayer(name="people", masks=["people"], blank=True))
    assert big_models(project) == {"cutout"}


GREEN = Pen(name="green", width_mm=0.6, color="#2E7D32")


def test_a_layer_pen_draws_its_part_and_only_that(tmp_path: Path) -> None:
    left = _mask(tmp_path / "a.png", 0, 80)
    plain = draw_project(_project(tmp_path))
    drawing = draw_project(_project(tmp_path, StyleLayer(name="tree", masks=[left], pen=GREEN)))
    by_name = dict(zip([pen.name for pen in drawing.pens], drawing.strokes_by_pen, strict=True))
    assert set(by_name) == {"fine", "green"}
    scale = drawing.working_size_px[0] / WIDTH
    assert max(line.bounds[2] for line in by_name["green"]) <= 81 * scale
    assert min(line.bounds[0] for line in by_name["fine"]) >= 79 * scale
    # Twice the width needs about half the lines for the same tone.
    assert _ink(drawing, 0, 78) < 0.75 * _ink(plain, 0, 78)
    assert _ink(drawing, 82, WIDTH) == pytest.approx(_ink(plain, 82, WIDTH), rel=0.05)


def test_the_same_pen_is_taken_up_once(tmp_path: Path) -> None:
    masks = [_mask(tmp_path / f"{i}.png", 40 * i, 40 * i + 40) for i in range(4)]
    project = _project(
        tmp_path,
        StyleLayer(name="a", masks=masks[:1], pen=GREEN),
        StyleLayer(name="b", masks=masks[1:2], pen=GREEN.model_copy(update={"name": "leaf"})),
        StyleLayer(name="c", masks=masks[2:3], pen=GREEN.model_copy(update={"width_mm": 0.8})),
    )
    assert project.pen is not None
    project.layers.append(StyleLayer(name="d", masks=masks[3:], pen=project.pen))
    drawing = draw_project(project)
    assert sorted(pen.name for pen in drawing.pens) == ["fine", "green", "green_layer"]
    assert all(drawing.strokes_by_pen)


def test_project_file_takes_a_pen_by_name_or_width_and_colour(tmp_path: Path) -> None:
    def pen(value: object) -> Pen | None:
        return StyleLayer.model_validate({"name": "a", "masks": ["any"], "pen": value}).pen

    chosen = [pen("red_fine"), pen("0.5,#2E7D32"), pen(0.7)]
    assert [(p.width_mm, p.color) for p in chosen if p] == [
        (0.3, "red"),
        (0.5, "#2E7D32"),
        (0.7, "#000000"),
    ]
    with pytest.raises(ValidationError, match="pen"):
        pen("very thick")
    project = _project(
        tmp_path, StyleLayer(name="a", masks=[_mask(tmp_path / "a.png", 0, 9)], pen=GREEN)
    )
    save_yaml(project, tmp_path / "project.yaml")
    assert load_yaml(tmp_path / "project.yaml").layers == project.layers


def test_a_layer_pen_is_not_recoloured_from_the_cache(tmp_path: Path) -> None:
    """Another main pen colour reorders the pens, so the drawing is not reused."""
    mask = _mask(tmp_path / "a.png", 0, 80)
    keys = {}
    for name, pen in (("one pen", None), ("two pens", GREEN)):
        project = _project(tmp_path, StyleLayer(name="a", masks=[mask], density=0.5, pen=pen))
        assert project.pen is not None
        red = project.model_copy(update={"pen": project.pen.model_copy(update={"color": "red"})})
        assert project.draws_with_one_pen is (pen is None)
        keys[name] = [stage_keys(p).drawing for p in (project, red)]
    assert keys["one pen"][0] == keys["one pen"][1]
    assert len({*keys["one pen"], *keys["two pens"]}) == 3
