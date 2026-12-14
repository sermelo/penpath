"""End-to-end tests for --skin on styles beyond pen-and-ink."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from click.testing import CliRunner
from PIL import Image, ImageDraw

from penpath.cli.main import main
from penpath.core.drawing.pfm_regions import RegionsSettings, regions_strokes
from penpath.core.image.skin import skin_mask


def _face(path: Path) -> None:
    image = Image.new("RGB", (180, 210), (50, 75, 60))
    draw = ImageDraw.Draw(image)
    draw.ellipse((35, 25, 145, 155), fill=(224, 172, 140))
    draw.ellipse((65, 75, 80, 86), fill=(25, 18, 18))
    draw.ellipse((100, 75, 115, 86), fill=(25, 18, 18))
    draw.arc((65, 105, 115, 135), 0, 180, fill=(75, 30, 30), width=4)
    draw.rectangle((40, 150, 140, 205), fill=(180, 40, 40))
    image.save(path)


def _convert(runner: CliRunner, source: Path, output: Path, *extra: str):
    return runner.invoke(
        main,
        [
            "convert",
            str(source),
            str(output),
            "--pfm",
            "hatch",
            "--max-resolution",
            "140",
            "--no-vpype",
            "--no-auto-equalize",
            "--no-auto-orient",
            "--no-background",
            *extra,
        ],
    )


def test_without_skin_option_output_is_byte_identical(tmp_path: Path) -> None:
    source = tmp_path / "face.png"
    _face(source)
    runner = CliRunner()
    first = tmp_path / "first.svg"
    second = tmp_path / "second.svg"
    assert _convert(runner, source, first).exit_code == 0
    assert _convert(runner, source, second, "--skin", "off").exit_code == 0
    assert first.read_bytes() == second.read_bytes()


def test_skin_auto_lights_the_face_and_adds_feature_lines(tmp_path: Path) -> None:
    source = tmp_path / "face.png"
    _face(source)
    runner = CliRunner()
    plain = tmp_path / "plain.svg"
    toned = tmp_path / "toned.svg"
    assert _convert(runner, source, plain).exit_code == 0
    result = _convert(runner, source, toned, "--skin", "auto")
    assert result.exit_code == 0, result.output
    assert "Skin mask:" in result.output
    assert plain.read_bytes() != toned.read_bytes()


def test_skin_auto_is_resolved_for_hatch_and_regions(tmp_path: Path) -> None:
    source = tmp_path / "face.png"
    _face(source)
    mask = tmp_path / "skin.png"
    Image.fromarray(skin_mask(Image.open(source)).astype(np.uint8) * 255).save(mask)
    runner = CliRunner()
    for pfm in ("hatch", "patch_hatch", "flow_hatch", "regions"):
        out = tmp_path / f"{pfm}.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(source),
                str(out),
                "--pfm",
                pfm,
                "--max-resolution",
                "64",
                "--no-vpype",
                "--no-auto-equalize",
                "--no-auto-orient",
                "--skin",
                "auto",
            ],
        )
        assert result.exit_code == 0, (pfm, result.output)
        assert result.output.count("Skin mask:") == 1


def test_regions_accepts_skin_kind_treatment(tmp_path: Path) -> None:
    source = tmp_path / "face.png"
    _face(source)
    mask = tmp_path / "skin.png"
    Image.fromarray(skin_mask(Image.open(source)).astype(np.uint8) * 255).save(mask)
    image = Image.open(source).convert("L")
    base = RegionsSettings(colour="", seed=1, skin=str(mask))
    treated = base.model_copy(update={"treatments": {"skin": "stipple"}})
    plain_lines = regions_strokes(image, base, pixels_per_mm=4.0, pen_width_mm=0.3)
    treated_lines = regions_strokes(image, treated, pixels_per_mm=4.0, pen_width_mm=0.3)
    assert plain_lines
    assert treated_lines
    assert [line.wkt for line in plain_lines] != [line.wkt for line in treated_lines]
