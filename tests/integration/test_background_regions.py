"""Background drawn as its own region: ``--background-density/-pfm/-gap`` (#255)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from shapely.geometry import LineString, box

from penpath.cli.main import main
from penpath.core.svg_parse import parse_svg_strokes


def _inputs(tmp_path: Path) -> tuple[Path, Path]:
    """A top-to-bottom grey ramp and a mask with the left half as the subject.

    Both halves hold the same tones, so only the density setting differs.
    """
    photo = tmp_path / "ramp.png"
    ramp = np.linspace(30, 230, 120, dtype=np.float64)[:, None].repeat(160, axis=1)
    Image.fromarray(ramp.astype(np.uint8)).save(photo)
    mask = np.zeros((120, 160), dtype=np.uint8)
    mask[:, :80] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask).save(mask_path)
    return photo, mask_path


def _lengths(svg: Path) -> tuple[float, float]:
    """Drawn length left and right of the page's vertical centre line (x = 80 mm)."""
    left_half = box(-1.0, -1.0, 80.0, 1000.0)
    left = right = 0.0
    for stroke in parse_svg_strokes(svg):
        if stroke.pen_up or len(stroke.polyline) < 2:
            continue
        line = LineString(stroke.polyline)
        inside = line.intersection(left_half).length
        left += inside
        right += line.length - inside
    return left, right


def _convert(tmp_path: Path, name: str, *extra: str) -> Path:
    photo, mask = _inputs(tmp_path)
    output = tmp_path / f"{name}.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(output), "--no-vpype", "-q",
            "--no-auto-equalize", "--paper", "160x120", "--margin", "0",
            "-s", "seed=1", *extra, "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return output


@pytest.mark.parametrize("pfm", ["flow_hatch", "patch_hatch", "hatch"])
def test_half_density_thins_only_the_background(tmp_path: Path, pfm: str) -> None:
    full_left, full_right = _lengths(_convert(tmp_path, "full", "--pfm", pfm))
    half_left, half_right = _lengths(
        _convert(tmp_path, "half", "--pfm", pfm, "--background-density", "0.5")
    )
    assert half_left == pytest.approx(full_left, rel=0.1)
    assert half_right < 0.75 * full_right
    assert half_right > 0.2 * full_right  # sparser, not blank


def test_density_one_is_unchanged(tmp_path: Path) -> None:
    plain = _convert(tmp_path, "plain", "--pfm", "flow_hatch")
    one = _convert(tmp_path, "one", "--pfm", "flow_hatch", "--background-density", "1")
    assert plain.read_bytes() == one.read_bytes()


def test_other_styles_are_a_clear_error(tmp_path: Path) -> None:
    photo, mask = _inputs(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(tmp_path / "x.svg"), "--no-vpype", "-q",
            "--background-density", "0.5", "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code != 0
    assert "hatch, patch_hatch and flow_hatch" in result.output


def test_density_out_of_range_is_rejected(tmp_path: Path) -> None:
    photo, _ = _inputs(tmp_path)
    result = CliRunner().invoke(
        main, ["convert", str(photo), "-o", str(tmp_path / "x.svg"), "--background-density", "0.1"]
    )
    assert result.exit_code == 2


def test_background_pfm_changes_only_the_background(tmp_path: Path) -> None:
    plain = _lengths(_convert(tmp_path, "plain", "--pfm", "flow_hatch"))
    mixed = _lengths(
        _convert(tmp_path, "mixed", "--pfm", "flow_hatch", "--background-pfm", "hatch")
    )
    hatch = _lengths(_convert(tmp_path, "hatch", "--pfm", "hatch"))
    assert mixed[0] == pytest.approx(plain[0], rel=0.1)
    assert mixed[1] == pytest.approx(hatch[1], rel=0.1)


def test_background_pfm_takes_a_preset_and_density(tmp_path: Path) -> None:
    full = _lengths(
        _convert(tmp_path, "full", "--pfm", "stipple", "--background-pfm", "flow_hatch:single")
    )
    half = _lengths(
        _convert(
            tmp_path, "half", "--pfm", "stipple", "--background-pfm", "flow_hatch:single",
            "--background-density", "0.5",
        )
    )  # fmt: skip
    assert half[0] == pytest.approx(full[0], rel=0.1)
    assert half[1] < 0.75 * full[1]


def test_density_checks_the_background_style(tmp_path: Path) -> None:
    photo, mask = _inputs(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(tmp_path / "x.svg"), "--no-vpype", "-q",
            "--pfm", "flow_hatch", "--background-pfm", "stipple",
            "--background-density", "0.5", "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code != 0
    assert "not stipple" in result.output


def test_unknown_background_pfm_is_a_clear_error(tmp_path: Path) -> None:
    photo, mask = _inputs(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(tmp_path / "x.svg"), "--no-vpype", "-q",
            "--background-pfm", "nope", "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code != 0
    assert "background_pfm" in result.output


def test_background_gap_leaves_a_blank_band(tmp_path: Path) -> None:
    gap = _convert(tmp_path, "gap", "--pfm", "hatch", "--background-gap", "5")
    band = box(80.5, -1.0, 84.5, 1000.0)
    inside = 0.0
    for stroke in parse_svg_strokes(gap):
        if not stroke.pen_up and len(stroke.polyline) >= 2:
            inside += LineString(stroke.polyline).intersection(band).length
    plain = _convert(tmp_path, "plain", "--pfm", "hatch")
    before = sum(
        LineString(s.polyline).intersection(band).length
        for s in parse_svg_strokes(plain)
        if not s.pen_up and len(s.polyline) >= 2
    )
    assert before > 0.0
    assert inside == 0.0
    left, right = _lengths(gap)
    assert left > 0.0
    assert right > 0.0


def _layer_lengths(svg: Path) -> dict[str, tuple[float, float]]:
    """Left/right drawn length per Inkscape layer label."""
    import xml.etree.ElementTree as ET

    labels = [
        g.get("{http://www.inkscape.org/namespaces/inkscape}label")
        for g in ET.parse(svg).getroot().iter("{http://www.w3.org/2000/svg}g")
        if g.get("{http://www.inkscape.org/namespaces/inkscape}groupmode") == "layer"
    ]
    left_half = box(-1.0, -1.0, 80.0, 1000.0)
    out: dict[str, tuple[float, float]] = {}
    for label in labels:
        assert label is not None
        left = right = 0.0
        for stroke in parse_svg_strokes(svg, layer=label):
            if stroke.pen_up or len(stroke.polyline) < 2:
                continue
            line = LineString(stroke.polyline)
            inside = line.intersection(left_half).length
            left += inside
            right += line.length - inside
        out[label] = (left, right)
    return out


def test_background_pen_draws_the_background_as_its_own_layer(tmp_path: Path) -> None:
    svg = _convert(tmp_path, "pen", "--pfm", "hatch", "--background-pen", "0.3,#8a8a8a")
    layers = _layer_lengths(svg)
    assert set(layers) == {"fine", "0.3-#8a8a8a"}
    subject_left, subject_right = layers["fine"]
    back_left, back_right = layers["0.3-#8a8a8a"]
    assert subject_left > 0.0
    assert subject_right < 0.02 * subject_left  # the main pen stays on the subject
    assert back_right > 0.0
    assert back_left < 0.02 * back_right  # the background pen stays off it
    assert "#8a8a8a" in svg.read_text()


def test_background_pen_with_density_spaces_by_its_own_width(tmp_path: Path) -> None:
    thin = _layer_lengths(
        _convert(tmp_path, "thin", "--pfm", "hatch", "--background-pen", "0.3,#8a8a8a")
    )["0.3-#8a8a8a"][1]
    sparse_args = [
        "--pfm",
        "hatch",
        "--background-pen",
        "0.3,#8a8a8a",
        "--background-density",
        "0.5",
    ]
    sparse = _layer_lengths(_convert(tmp_path, "sparse", *sparse_args))["0.3-#8a8a8a"][1]
    assert 0.2 * thin < sparse < 0.75 * thin


def test_background_pen_with_the_main_pen_name_gets_its_own_layer(tmp_path: Path) -> None:
    svg = _convert(tmp_path, "same", "--pfm", "hatch", "--background-pen", "fine")
    assert set(_layer_lengths(svg)) == {"fine", "fine_background"}


def test_background_pen_is_refused_with_a_palette(tmp_path: Path) -> None:
    photo, mask = _inputs(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(tmp_path / "x.svg"), "--no-vpype", "-q",
            "--palette", "stabilo_88", "--background-pen", "fine",
            "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code != 0
    assert "one pen" in result.output


def test_subject_outline_adds_the_silhouette_in_the_main_pen(tmp_path: Path) -> None:
    plain = _layer_lengths(_convert(tmp_path, "plain", "--pfm", "hatch", "--background-gap", "3"))
    outline_args = ["--pfm", "hatch", "--background-gap", "3", "--subject-outline"]
    outlined = _layer_lengths(_convert(tmp_path, "outline", *outline_args))
    assert set(outlined) == {"fine"}
    added = sum(outlined["fine"]) - sum(plain["fine"])
    # The subject's edge on the page is the line x = 80 mm, 120 mm long.
    assert 100.0 < added < 140.0
