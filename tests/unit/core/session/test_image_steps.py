"""Image steps stored as session assets (#337): crop/rotate, cutout, erase, upscale, denoise.

The ML models are replaced by stand-ins (``monkeypatch``) so these tests run
offline and fast; the real models are exercised by the CLI's own tests and the
``ml-models`` CI job. Crop/rotate and denoise run for real. Photos are the
public-domain/CC0 fixtures (see ``tests/fixtures/images/reference/README.md``).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from penpath.core.image import cutout as cutout_module
from penpath.core.image import inpaint as inpaint_module
from penpath.core.image import prompt_mask as prompt_module
from penpath.core.image import upscale as upscale_module
from penpath.core.image.load import load_image
from penpath.core.project import load_yaml
from penpath.core.session import (
    Session,
    SessionError,
    create_session,
    export_project,
    load_session,
    save_session,
)
from penpath.core.session.image_steps import (
    add_asset,
    crop_rotate,
    current_image,
    cutout,
    denoise,
    erase,
    upscale,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference"
PHOTO = FIXTURES / "photo.jpg"  # CC0 lake, 1280x853
CIRCLE = FIXTURES / "circle.png"  # generated, 400x400
IN_ASSETS = "{session}/assets/"


@pytest.fixture
def made(tmp_path: Path) -> tuple[Session, Path]:
    """A session on the small lake photo."""
    folder = tmp_path / "lake.penpath"
    return create_session(folder, PHOTO), folder


def _left_half(image: Image.Image) -> np.ndarray:
    mask = np.zeros((image.height, image.width))
    mask[:, : image.width // 2] = 1.0
    return mask


def _in_assets(path: Path, folder: Path) -> bool:
    return path.parent == (folder / "assets").resolve()


# -- assets ----------------------------------------------------------------------------


def test_add_asset_is_content_addressed(tmp_path: Path) -> None:
    """Equal pixels are stored once; different pixels get another file."""
    red = Image.new("RGB", (8, 8), "red")
    first = add_asset(tmp_path, red)
    again = add_asset(tmp_path, red.copy())
    blue = add_asset(tmp_path, Image.new("RGB", (8, 8), "blue"))

    assert first == again != blue
    assert first.suffix == ".png"
    assert sorted(p.name for p in (tmp_path / "assets").iterdir()) == sorted(
        {first.name, blue.name}
    )
    assert np.array_equal(np.asarray(Image.open(first)), np.asarray(red))


# -- crop / rotate -------------------------------------------------------------------------


def test_rotate_90_and_crop(made: tuple[Session, Path]) -> None:
    """A quarter turn swaps the sides; the box is in rotated pixels."""
    session, folder = made
    node = crop_rotate(session, folder, rotate=90, box=(10, 20, 410, 320))

    picture = current_image(node)
    assert picture.size == (400, 300)
    assert node.kind == "image"
    assert node.label == "crop + rotate"
    assert node.params["step"] == "crop_rotate"
    assert node.params["box"] == [10, 20, 410, 320]
    assert node.params["source"] == str(session.root.draft().image.path)
    assert _in_assets(node.draft().image.path, folder)
    assert session.active is node
    # the box really is from the rotated photo
    rotated = load_image(PHOTO).rotate(90, expand=True).crop((10, 20, 410, 320))
    assert np.array_equal(np.asarray(picture), np.asarray(rotated.convert(picture.mode)))


def test_free_angle_grows_the_canvas_with_white_corners(made: tuple[Session, Path]) -> None:
    """A non-right angle keeps every pixel and fills the corners with white."""
    session, folder = made
    picture = current_image(crop_rotate(session, folder, rotate=10))

    assert picture.width > 1280 and picture.height > 853
    assert picture.convert("RGB").getpixel((0, 0)) == (255, 255, 255)


def test_free_angle_on_a_cutout_keeps_transparent_corners(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a cut-out, rotated corners stay transparent (paper), not white."""
    session, folder = made
    monkeypatch.setattr(cutout_module, "subject_mask", lambda image, *a, **k: _left_half(image))
    cutout(session, folder)
    picture = current_image(crop_rotate(session, folder, rotate=15))

    assert picture.mode == "RGBA"
    assert picture.getpixel((0, 0))[3] == 0


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({}, "angle or a box"),
        ({"box": (0, 0, 2000, 10)}, "outside"),
        ({"box": (10, 10, 10, 20)}, "no area"),
    ],
)
def test_crop_rotate_errors(made: tuple[Session, Path], kwargs: dict, match: str) -> None:
    """No change, or a box outside the picture, is refused and makes no node."""
    session, folder = made
    with pytest.raises(SessionError, match=match):
        crop_rotate(session, folder, **kwargs)
    assert len(session) == 1


# -- cutout --------------------------------------------------------------------------------


def test_cutout_by_subject(made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """The subject mask becomes alpha; ``remove_background`` is cleared."""
    session, folder = made
    calls: list[str] = []

    def fake_mask(image: Image.Image, subject: str, **kwargs: object) -> np.ndarray:
        calls.append(subject)
        return _left_half(image)

    monkeypatch.setattr(cutout_module, "subject_mask", fake_mask)
    start = session.root.draft()
    start.image.remove_background = "any"
    session.apply("image", start)

    node = cutout(session, folder, subject="any")

    picture = current_image(node)
    assert calls == ["any"]
    assert picture.mode == "RGBA"
    assert picture.getpixel((10, 10))[3] == 255
    assert picture.getpixel((1270, 10))[3] == 0
    assert node.draft().image.remove_background is None
    assert node.params == {
        "step": "cutout",
        "refine": True,
        "subject": "any",
        "source": str(start.image.path),
    }
    assert node.label == "cut out (any)"


def test_cutout_by_points_uses_the_prompt_model(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Points or a box go to MobileSAM; they are kept in the parameters."""
    session, folder = made
    seen: dict[str, object] = {}

    def fake_prompt(image: Image.Image, points: list, **kwargs: object) -> np.ndarray:
        seen.update(points=points, **kwargs)
        return _left_half(image)

    monkeypatch.setattr(prompt_module, "prompt_mask", fake_prompt)
    node = cutout(session, folder, points=[(100, 200)], exclude=[(900, 50)], refine=False)

    assert seen["points"] == [(100, 200)]
    assert seen["exclude"] == [(900, 50)]
    assert node.params["points"] == [[100, 200]]
    assert node.params["exclude"] == [[900, 50]]
    assert node.params["part"] == "auto"
    assert "subject" not in node.params
    assert current_image(node).mode == "RGBA"


# -- erase ------------------------------------------------------------------------------------


def test_erase_stores_the_mask_and_the_result(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The painted mask is an asset named in the parameters; the result is the new picture."""
    session, folder = made
    got: dict[str, object] = {}

    def fake_erase(image: Image.Image, region: np.ndarray, **kwargs: object) -> Image.Image:
        got["region"] = region
        got.update(kwargs)
        return Image.new("RGB", image.size, "green")

    monkeypatch.setattr(inpaint_module, "erase", fake_erase)
    painted = np.zeros((853, 1280), dtype=bool)
    painted[100:200, 300:400] = True

    node = erase(session, folder, painted, grow=5)

    assert current_image(node).getpixel((0, 0)) == (0, 128, 0)
    mask_path = Path(str(node.params["mask"]))
    assert _in_assets(mask_path, folder)
    assert np.array_equal(np.asarray(Image.open(mask_path)) > 0, painted)
    assert np.array_equal(got["region"], painted)  # type: ignore[arg-type]
    assert got["grow"] == 5
    assert node.params["step"] == "erase"


def test_erase_takes_a_mask_picture_and_checks_its_size(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A white-on-black mask picture works; a wrong size is refused."""
    session, folder = made
    monkeypatch.setattr(inpaint_module, "erase", lambda image, region, **k: image.convert("RGB"))
    mask = Image.new("L", (1280, 853), 0)
    mask.paste(255, (0, 0, 50, 50))
    erase(session, folder, mask)

    with pytest.raises(SessionError, match="mask is 10x10"):
        erase(session, folder, Image.new("L", (10, 10)))


# -- upscale / denoise ----------------------------------------------------------------------


def test_upscale_clears_the_convert_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The enlarged picture is stored; ``image.upscale`` is cleared."""
    session = create_session(tmp_path / "s", CIRCLE)
    monkeypatch.setattr(
        upscale_module, "upscale", lambda image, **k: image.resize((image.width * 4,) * 2)
    )
    start = session.root.draft()
    start.image.upscale = "auto"
    session.apply("image", start)

    node = upscale(session, tmp_path / "s")

    assert current_image(node).size == (1600, 1600)
    assert node.draft().image.upscale is None
    assert node.label == "upscale 4x"


def test_denoise_runs_and_keeps_transparency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Denoise works for real on a small photo and keeps a cut-out's alpha."""
    folder = tmp_path / "s"
    session = create_session(folder, CIRCLE)
    monkeypatch.setattr(cutout_module, "subject_mask", lambda image, *a, **k: _left_half(image))
    cut = cutout(session, folder)

    node = denoise(session, folder, strength=0.5)

    picture = current_image(node)
    assert picture.mode == "RGBA"
    assert np.array_equal(
        np.asarray(picture.getchannel("A")), np.asarray(current_image(cut).getchannel("A"))
    )
    assert node.params["strength"] == 0.5


# -- saving and exporting -------------------------------------------------------------------


def test_steps_survive_save_load_and_export(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Asset paths are stored relative to the folder; an exported YAML names the asset PNG."""
    session, folder = made
    monkeypatch.setattr(inpaint_module, "erase", lambda image, region, **k: image.convert("RGB"))
    crop_rotate(session, folder, box=(0, 0, 640, 480))
    node = erase(session, folder, np.zeros((480, 640), dtype=bool))
    save_session(session, folder)

    data = json.loads((folder / "session.json").read_text())
    saved = data["nodes"][-1]
    assert saved["project"]["image"]["path"].startswith(IN_ASSETS)
    assert saved["params"]["mask"].startswith(IN_ASSETS)
    assert saved["params"]["source"].startswith(IN_ASSETS)

    loaded = load_session(folder)
    assert loaded.problems == []
    assert loaded.session.node(node.id).params == node.params

    command = export_project(session, node.id, tmp_path / "pick.yaml")
    project = load_yaml(tmp_path / "pick.yaml")
    assert project.image.path == node.draft().image.path
    assert load_image(project.image.path).size == (640, 480)
    assert command.startswith("penpath convert --project")
