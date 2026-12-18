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
    edit_step,
    export_project,
    load_session,
    save_session,
)
from penpath.core.session.image_steps import (
    add_asset,
    apply_result,
    compute,
    crop_rotate,
    current_image,
    cutout,
    cutout_params,
    denoise,
    download_models,
    erase,
    missing_models,
    models_for,
    needs_rerun,
    rerun_input,
    rerun_stale,
    stale_on_path,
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


# -- compute / apply split, models, stale reruns (#350) -----------------------------------


def test_compute_needs_no_session_and_apply_adds_the_node(made: tuple[Session, Path]) -> None:
    """``compute`` only makes the picture; ``apply_result`` stores it as the active node's child."""
    session, folder = made
    params = {"step": "crop_rotate", "rotate": 90.0, "box": [0, 0, 100, 50]}
    result = compute(current_image(session.active), params)
    assert result.image.size == (100, 50)
    assert len(session) == 1
    node = apply_result(session, folder, result)
    assert node.params == {**params, "source": str(session.root.draft().image.path)}
    assert node.label == "crop + rotate"
    with pytest.raises(SessionError, match="unknown image step"):
        compute(current_image(node), {"step": "nope"})


def test_cutout_result_carries_its_mask(
    made: tuple[Session, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    session, _folder = made
    monkeypatch.setattr(cutout_module, "subject_mask", lambda image, *a, **k: _left_half(image))
    result = compute(current_image(session.active), cutout_params(subject="any"))
    assert result.mask is not None and result.mask.shape == (853, 1280)
    assert result.reset == {"remove_background": None}


def test_models_for_each_step() -> None:
    """Which model files a step loads; crop and denoise need none."""
    from penpath.core.image.cutout import MODELS
    from penpath.core.image.inpaint import LAMA_MODEL
    from penpath.core.image.prompt_mask import DECODER_MODEL, ENCODER_MODEL
    from penpath.core.image.upscale import UPSCALE_MODEL

    assert models_for(cutout_params(subject="any")) == [MODELS["any"].file]
    assert models_for(cutout_params(points=[(1, 2)])) == [ENCODER_MODEL, DECODER_MODEL]
    assert models_for({"step": "erase"}) == [LAMA_MODEL]
    assert models_for({"step": "upscale"}) == [UPSCALE_MODEL]
    assert models_for({"step": "denoise"}) == models_for({"step": "crop_rotate"}) == []


def test_missing_models_and_download_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model is missing until its file is in the cache; download reports over all files."""
    from penpath.core.image import depth_model

    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path))
    data = b"model bytes"
    model = depth_model.ModelFile(
        "fake.onnx", "https://example.invalid/fake.onnx", _sha(data), len(data), "MIT"
    )
    monkeypatch.setattr("penpath.core.session.image_steps.models_for", lambda params: [model])
    assert missing_models({"step": "upscale"}) == [model]

    class Response:
        def __init__(self) -> None:
            self.chunks = [data[:4], data[4:], b""]

        def read(self, _size: int) -> bytes:
            return self.chunks.pop(0)

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(depth_model.urllib.request, "urlopen", lambda url, timeout: Response())
    seen: list[tuple[int, int]] = []
    download_models([model], lambda done, total: seen.append((done, total)))
    assert seen == [(4, len(data)), (len(data), len(data))]
    assert missing_models({"step": "upscale"}) == []


def test_a_stopped_download_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from penpath.core.cancel import Cancelled
    from penpath.core.image import depth_model

    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path))
    model = depth_model.ModelFile("fake.onnx", "https://example.invalid/x", "0" * 64, 10, "MIT")

    class Response:
        def read(self, _size: int) -> bytes:
            return b"12345"

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(depth_model.urllib.request, "urlopen", lambda url, timeout: Response())

    def stop(_done: int, _total: int) -> None:
        raise Cancelled

    with pytest.raises(Cancelled):
        download_models([model], stop)
    assert list((tmp_path / "models").iterdir()) == []


def _stale_chain(tmp_path: Path) -> tuple[Session, Path, dict[str, str]]:
    """Root -> orientation step -> denoise -> drawing; then the orientation edited (replay)."""
    folder = tmp_path / "s"
    session = create_session(folder, CIRCLE)
    turned = session.root.draft()
    turned.image.auto_orient = False
    first = session.apply("image", turned, label="no orient")
    clean = denoise(session, folder, strength=0.5)
    draw = session.apply("draw", session.active.draft(), label="draw")
    replayed = edit_step(session, first.id, {"image.auto_orient": True})
    ids = {old: new.id for old, new in replayed.nodes.items()}
    return session, folder, {"denoise": ids[clean.id], "draw": ids[draw.id], "old": clean.id}


def test_a_replayed_image_step_is_stale_until_rerun(tmp_path: Path) -> None:
    session, folder, ids = _stale_chain(tmp_path)
    stale = session.node(ids["denoise"])
    assert needs_rerun(stale) and stale.status == "stale"
    assert [n.id for n in stale_on_path(session, ids["draw"])] == [ids["denoise"]]
    placeholder = stale.draft().image.path
    assert session.node(ids["draw"]).draft().image.path == placeholder

    node = rerun_stale(session, folder, ids["denoise"])

    assert node.id == ids["denoise"] and node.status == "new"
    assert not needs_rerun(node) and stale_on_path(session, ids["draw"]) == []
    assert node.params["replay"]["rerun_done"] is True  # type: ignore[index]
    new_path = node.draft().image.path
    assert _in_assets(new_path, folder)
    assert session.node(ids["draw"]).draft().image.path == new_path  # below follows
    assert session.node(ids["old"]).draft().image.path == placeholder  # old chain untouched
    with pytest.raises(SessionError, match="does not need"):
        rerun_input(session, ids["denoise"])


def test_a_rerun_survives_save_and_load(tmp_path: Path) -> None:
    session, folder, ids = _stale_chain(tmp_path)
    rerun_stale(session, folder, ids["denoise"])
    save_session(session, folder)
    loaded = load_session(folder).session
    assert loaded.node(ids["denoise"]).status == "new"
    assert stale_on_path(loaded, ids["draw"]) == []


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()
