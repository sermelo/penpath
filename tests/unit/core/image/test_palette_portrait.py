"""Tests for palette portrait fixes (#306)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from click.testing import CliRunner
from PIL import Image, ImageDraw

from penpath.cli.main import main
from penpath.core.drawing.key_layer import key_layer_strokes
from penpath.core.image.separate import separate_palette
from penpath.core.image.skin import skin_mask
from penpath.core.models import Pen
from penpath.presets.palettes import get_palette


def _face() -> Image.Image:
    image = Image.new("RGB", (240, 280), (40, 100, 55))
    draw = ImageDraw.Draw(image)
    draw.ellipse((45, 25, 195, 205), fill=(224, 172, 140))
    draw.ellipse((88, 100, 106, 114), fill=(25, 20, 20))
    draw.arc((90, 150, 150, 185), 0, 180, fill=(70, 25, 25), width=4)
    draw.rectangle((50, 205, 190, 275), fill=(180, 35, 35))
    return image


def test_palette_skin_keeps_brown_and_black_off_the_face() -> None:
    image = _face()
    skin = skin_mask(image)
    assert skin.any()
    pens = list(get_palette("stabilo_88").pens)
    for method in ("mix", "nearest"):
        channels = {
            pen.name: np.asarray(channel) for pen, channel in separate_palette(image, pens, method)
        }
        brown = channels["stabilo_88_brown"]
        black = channels["stabilo_88_black"]
        pink = channels["stabilo_88_pink"]
        assert np.all(brown[skin] == 255)
        assert np.all(black[skin] == 255)
        assert np.all(channels["stabilo_88_red"][skin] == 255)
        assert int(np.count_nonzero(pink[skin] < 255)) < int(skin.sum()) * 0.2
        # The red coat outside the skin still has colour coverage.
        coat = ~skin & (np.arange(image.height)[:, None] > 210)
        assert np.any(channels["stabilo_88_red"][coat] < 255)


def test_palette_skin_stays_paper_without_a_light_warm_pen(tmp_path: Path) -> None:
    from penpath.core.models import Pen

    image = _face()
    skin = skin_mask(image)
    pens = [
        Pen(name="red", width_mm=0.4, color="#E4002B"),
        Pen(name="brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="black", width_mm=0.4, color="#000000"),
    ]
    channels = {pen.name: np.asarray(layer) for pen, layer in separate_palette(image, pens, "mix")}
    assert all(np.all(channel[skin] == 255) for channel in channels.values())


def test_palette_skin_split_does_not_touch_colour_chart() -> None:
    chart = Image.new("RGB", (60, 60), (255, 140, 20))
    pens = list(get_palette("stabilo_88").pens)
    # An orange square is not a skin patch (its chroma/shape fail the mask).
    assert not skin_mask(chart).any()
    channels = separate_palette(chart, pens, "mix")
    assert any(np.any(np.asarray(channel) < 255) for _, channel in channels)


def test_smooth_key_layer_rounds_polygons() -> None:
    image = Image.new("L", (180, 180), 255)
    ImageDraw.Draw(image).ellipse((40, 40, 140, 140), fill=0)
    sharp = key_layer_strokes(image)
    smooth = key_layer_strokes(image, smooth=True, pixels_per_mm=5.0)
    assert sharp and smooth
    assert [line.wkt for line in sharp] != [line.wkt for line in smooth]
    assert all(line.is_valid and line.length > 0 for line in smooth)
    assert len(smooth[0].coords) > 2


def test_soft_background_keeps_colour_layer_with_palette(tmp_path: Path) -> None:
    source = tmp_path / "scene.png"
    image = Image.new("RGB", (160, 120), (30, 140, 60))
    ImageDraw.Draw(image).rectangle((0, 0, 40, 120), fill=(235, 235, 235))
    image.save(source)
    mask = tmp_path / "mask.png"
    mask_image = Image.new("L", (160, 120), 0)
    ImageDraw.Draw(mask_image).rectangle((0, 0, 40, 120), fill=255)
    mask_image.save(mask)
    output = tmp_path / "bg.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(source), str(output), "--pfm", "hatch",
            "--max-resolution", "100", "--no-vpype", "--no-auto-equalize",
            "--no-auto-orient", "--palette",
            "green=0.4,#00963E;brown=0.4,#7A4B23;black=0.4,#000000",
            "-f", f"soft_background:mask={mask},strength=0.6,contrast=0.5,blur=2",
            "--no-background", "--quiet",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    root = ET.parse(output).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    ink = "{http://www.inkscape.org/namespaces/inkscape}"
    counts = {
        group.get(ink + "label"): len(group.findall(ns + "path"))
        for group in root.iter(ns + "g")
        if group.get(ink + "groupmode") == "layer"
    }
    assert counts.get("green", 0) > 0, counts
    assert counts.get("green", 0) > counts.get("brown", 0), counts


def test_dark_foliage_mix_uses_green_not_brown() -> None:
    from penpath.core.models import Pen

    pens = [
        Pen(name="red", width_mm=0.4, color="#E4002B"),
        Pen(name="green", width_mm=0.4, color="#00963E"),
        Pen(name="brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="darkblue", width_mm=0.4, color="#1E3A8A"),
        Pen(name="black", width_mm=0.4, color="#000000"),
    ]
    for rgb in ((35, 60, 30), (45, 85, 45), (30, 70, 35)):
        swatch = Image.new("RGB", (30, 30), rgb)
        channels = {pen.name: np.asarray(layer) for pen, layer in separate_palette(swatch, pens)}
        assert np.any(channels["green"] < 255), rgb
        assert np.all(channels["brown"] == 255), (rgb, channels["brown"].min())


def test_softened_dark_green_background_has_green_not_brown(tmp_path: Path) -> None:
    from penpath.core.image.filters import soft_background

    image = Image.new("RGB", (120, 100), (35, 60, 30))
    ImageDraw.Draw(image).rectangle((0, 0, 30, 99), fill=(235, 235, 235))
    mask = tmp_path / "mask.png"
    mask_image = Image.new("L", (120, 100), 0)
    ImageDraw.Draw(mask_image).rectangle((0, 0, 30, 99), fill=255)
    mask_image.save(mask)
    softened = soft_background(
        image, mask=str(mask), strength=0.6, contrast=0.5, floor=0.1, palette_mode=True
    )
    assert np.asarray(softened)[80, 80, 1] > np.asarray(softened)[80, 80, 0]
    pens = [
        Pen(name="red", width_mm=0.4, color="#E4002B"),
        Pen(name="green", width_mm=0.4, color="#00963E"),
        Pen(name="brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="darkblue", width_mm=0.4, color="#1E3A8A"),
        Pen(name="black", width_mm=0.4, color="#000000"),
    ]
    channels = {pen.name: np.asarray(layer) for pen, layer in separate_palette(softened, pens)}
    assert channels["green"][80, 80] < 255
    assert channels["brown"][80, 80] == 255


def test_real_tree_foliage_keeps_green_pen_after_soft_background(tmp_path: Path) -> None:
    from penpath.core.image.filters import soft_background

    source = Path(__file__).resolve().parents[3] / "fixtures/images/colour/christmas_tree.jpg"
    with Image.open(source) as opened:
        image = opened.convert("RGB").resize((230, 290), Image.Resampling.LANCZOS)
    mask = tmp_path / "subject.png"
    mask_image = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask_image).rectangle((0, 0, 69, image.height), fill=255)
    mask_image.save(mask)
    softened = soft_background(
        image, mask=str(mask), strength=0.6, contrast=0.5, floor=0.1, palette_mode=True
    )
    pens = [
        Pen(name="red", width_mm=0.4, color="#E4002B"),
        Pen(name="green", width_mm=0.4, color="#00963E"),
        Pen(name="brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="darkblue", width_mm=0.4, color="#1E3A8A"),
        Pen(name="black", width_mm=0.4, color="#000000"),
    ]
    channels = {
        pen.name: 1.0 - np.asarray(layer, dtype=np.float64) / 255.0
        for pen, layer in separate_palette(softened, pens)
    }
    background = np.zeros((softened.height, softened.width), dtype=bool)
    background[:, 69:] = True
    original = np.asarray(image)
    greenish = (
        background
        & (original[..., 1] > original[..., 0] + 5)
        & (original[..., 1] > original[..., 2] + 5)
    )
    assert greenish.sum() > 1000
    green = float(channels["green"][greenish].mean())
    assert green > float(channels["brown"][greenish].mean())
    assert green > float(channels["darkblue"][greenish].mean())


def test_paper_mask_protect_keeps_lit_skin_off_white() -> None:
    from skimage.color import rgb2lab

    from penpath.core.image.background import mask_background

    face = Image.new("RGB", (120, 120), (224, 172, 140))
    unprotected = mask_background(face, method="local")
    assert np.asarray(unprotected.image).mean() > 250.0
    rgb = np.asarray(face, dtype=np.float64) / 255.0
    lab = rgb2lab(rgb)
    protect = (np.hypot(lab[..., 1], lab[..., 2]) >= 12.0) | skin_mask(face)
    protected = mask_background(face, method="local", protect=protect)
    assert np.array_equal(np.asarray(protected.image), np.asarray(face))
    assert protected.masked_percent == 0.0


def test_paper_mask_protect_keeps_dark_foliage_colour() -> None:
    from skimage.color import rgb2lab

    from penpath.core.image.background import mask_background

    tree = Image.new("RGB", (120, 120), (35, 60, 30))
    rgb = np.asarray(tree, dtype=np.float64) / 255.0
    lab = rgb2lab(rgb)
    protect = np.hypot(lab[..., 1], lab[..., 2]) >= 12.0
    assert protect.any()
    protected = mask_background(tree, method="local", protect=protect)
    assert np.array_equal(np.asarray(protected.image), np.asarray(tree))


def test_muted_greens_keep_a_readable_green_pen_share() -> None:
    """Sage and olive leaves get a green pen share the hatching can draw (#306 follow-up)."""
    palette = get_palette("stabilo_88")
    pens = [Pen(name=p.name, width_mm=0.4, color=p.color) for p in palette.pens]
    greens = [i for i, pen in enumerate(pens) if pen.name.endswith("green")]
    off_hue = [i for i, pen in enumerate(pens) if pen.name.endswith(("brown", "orange", "red"))]
    for rgb in ((141, 156, 97), (159, 164, 106), (105, 122, 77), (74, 94, 31)):
        swatch = Image.new("RGB", (8, 8), rgb)
        layers = separate_palette(swatch, pens)
        coverage = [1.0 - float(np.asarray(layer).mean()) / 255.0 for _, layer in layers]
        assert max(coverage[i] for i in greens) >= 0.25, (rgb, coverage)
        assert all(coverage[i] < 0.02 for i in off_hue), (rgb, coverage)
