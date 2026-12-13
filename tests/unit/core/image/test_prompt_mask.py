"""Tests for point/box object masks (no network, no onnxruntime needed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.image import prompt_mask as prompt_module
from penpath.core.image.prompt_mask import (
    DECODER_MODEL,
    ENCODER_MODEL,
    INPUT_SIZE,
    choose,
    encoder_input,
    prompt_mask,
    prompt_tensors,
)


def _masks(*shares: float, size: int = 100) -> np.ndarray:
    """Logit masks covering the given share of a ``size`` x ``size`` image (top rows)."""
    out = np.full((len(shares), size, size), -1.0, dtype=np.float32)
    for index, share in enumerate(shares):
        out[index].ravel()[: round(share * size * size)] = 1.0
    return out


class _Session:
    """Encoder or decoder stand-in: the decoder answers with fixed candidates."""

    feeds: ClassVar[list[dict[str, np.ndarray]]] = []
    shares: ClassVar[tuple[float, ...]] = (0.3, 0.6, 0.2, 0.1)
    scores: ClassVar[tuple[float, ...]] = (0.9, 0.8, 0.95, 0.7)

    def __init__(self, purpose: str) -> None:
        self.purpose = purpose

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        _Session.feeds.append(feeds)
        if "image" in feeds:
            return [np.zeros((1, 256, 64, 64), dtype=np.float32)]
        height, width = (int(v) for v in feeds["orig_im_size"])
        logits = _masks(*self.shares, size=max(height, width))[:, :height, :width]
        scores = np.asarray([self.scores], dtype=np.float32)
        return [logits[None], scores, np.zeros((1, 4, 256, 256), dtype=np.float32)]


@pytest.fixture
def fake_models(monkeypatch: pytest.MonkeyPatch) -> None:
    _Session.feeds = []
    monkeypatch.setattr(prompt_module, "model_path", lambda model, **_k: Path(model.name))
    monkeypatch.setattr(prompt_module, "onnx_session", lambda _p, purpose: _Session(purpose))


def test_encoder_input_scales_the_long_side_and_pads_with_the_mean() -> None:
    batch = encoder_input(Image.new("RGB", (200, 100), (10, 20, 30)))
    assert batch.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
    assert batch[0, :, 0, 0].tolist() == [10.0, 20.0, 30.0]
    assert batch[0, :, 511, 1023].tolist() == [10.0, 20.0, 30.0]
    assert batch[0, :, 600, 0] == pytest.approx([123.675, 116.28, 103.53])


def test_points_are_scaled_and_padded_like_sam() -> None:
    coords, labels = prompt_tensors((512, 256), [(100, 50)], exclude=[(10, 20)])
    assert coords.tolist() == [[[200, 100], [20, 40], [0, 0]]]
    assert labels.tolist() == [[1, 0, -1]]


def test_a_box_takes_the_corner_labels_and_no_padding() -> None:
    coords, labels = prompt_tensors((512, 256), box=(10, 20, 110, 120))
    assert coords.tolist() == [[[20, 40], [220, 240]]]
    assert labels.tolist() == [[2, 3]]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "at least one point"),
        ({"exclude": [(1, 1)]}, "at least one point"),
        ({"points": [(600, 10)]}, "outside"),
        ({"box": (50, 10, 20, 100)}, "left,top,right,bottom"),
    ],
)
def test_bad_prompts_are_refused(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        prompt_tensors((512, 256), **kwargs)


def test_one_point_chooses_among_the_three_answers() -> None:
    logits = _masks(0.3, 0.6, 0.2, 0.1)
    scores = np.array([0.99, 0.8, 0.95, 0.7])
    assert choose(logits, scores, ambiguous=True) == 2
    assert choose(logits, scores, ambiguous=False) == 0
    assert choose(logits, scores, ambiguous=True, part="whole") == 1
    assert choose(logits, scores, ambiguous=True, part="part") == 2
    assert choose(logits, scores, ambiguous=True, part="detail") == 3


def test_almost_empty_and_whole_frame_answers_are_dropped() -> None:
    logits = _masks(0.001, 0.001, 0.99, 0.4)
    scores = np.array([0.99, 0.99, 0.99, 0.5])
    assert choose(logits, scores, ambiguous=False) == 3
    assert choose(logits, scores, ambiguous=True, part="detail") == 3
    only_specks = _masks(0.3, 0.001, 0.002, 0.003)
    assert choose(only_specks, np.array([0.1, 0.2, 0.9, 0.3]), ambiguous=True) == 2


@pytest.mark.usefixtures("fake_models")
def test_prompt_mask_returns_the_chosen_answer_at_the_photo_size() -> None:
    mask = prompt_mask(Image.new("RGB", (80, 60)), [(10, 10)])
    assert mask.shape == (60, 80)
    assert set(np.unique(mask)) <= {0.0, 1.0}
    decoder_feeds = _Session.feeds[-1]
    assert decoder_feeds["orig_im_size"].tolist() == [60, 80]
    assert decoder_feeds["point_labels"].tolist() == [[1, -1]]
    expected = (_masks(*_Session.shares, size=80)[2, :60, :80] > 0).mean()
    assert mask.mean() == pytest.approx(expected)


def test_prompt_mask_rejects_an_unknown_part() -> None:
    with pytest.raises(ValueError, match="part must be one of"):
        prompt_mask(Image.new("RGB", (8, 8)), [(1, 1)], part="half")  # type: ignore[arg-type]


def test_models_are_pinned_on_penpaths_release() -> None:
    for model in (ENCODER_MODEL, DECODER_MODEL):
        assert model.url.startswith("https://github.com/sermelo/penpath/releases/download/")
        assert model.url.endswith(model.name)
        assert len(model.sha256) == 64
        assert model.licence == "Apache-2.0"


@pytest.mark.usefixtures("fake_models")
def test_cutout_command_keeps_the_object_at_a_point(tmp_path: Path) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), (200, 100, 50)).save(photo)
    result = CliRunner().invoke(
        main, ["cutout", str(photo), "--point", "10,10", "--no-refine", "--no-clean"]
    )
    assert result.exit_code == 0, result.output
    assert "object:" in result.output
    alpha = np.asarray(Image.open(tmp_path / "photo_cutout.png").getchannel("A"))
    assert alpha.shape == (60, 80)
    assert 0 < (alpha > 0).mean() < 1


@pytest.mark.usefixtures("fake_models")
def test_cutout_command_passes_box_exclude_and_part(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = {}

    def fake(image: Image.Image, points: Any, **kwargs: Any) -> np.ndarray:
        seen.update(points=points, **kwargs)
        return np.ones((image.height, image.width))

    monkeypatch.setattr("penpath.cli.commands.cutout.prompt_mask", fake)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60)).save(photo)
    args = ["--box", "1,2,30,40", "--exclude", "5,6", "--part", "whole", "--no-refine"]
    result = CliRunner().invoke(main, ["cutout", str(photo), *args])
    assert result.exit_code == 0, result.output
    assert seen["points"] == []
    assert seen["box"] == (1.0, 2.0, 30.0, 40.0)
    assert seen["exclude"] == [(5.0, 6.0)]
    assert seen["part"] == "whole"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--point", "1,2,3"], "expected X,Y"),
        (["--box", "1,2"], "LEFT,TOP,RIGHT,BOTTOM"),
        (["--exclude", "1,2"], "--exclude needs --point or --box"),
        (["--point", "500,10"], "outside"),
    ],
)
@pytest.mark.usefixtures("fake_models")
def test_cutout_command_reports_bad_prompts(tmp_path: Path, args: list[str], message: str) -> None:
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60)).save(photo)
    result = CliRunner().invoke(main, ["cutout", str(photo), *args])
    assert result.exit_code == 2
    assert message in result.output
