"""Tests for the optional depth model (no network, no onnxruntime needed)."""

from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.image import depth_model
from penpath.core.image.depth import DepthMapError, load_depth
from penpath.core.image.depth_model import (
    DepthModelError,
    ModelFile,
    auto_depth_path,
    cache_dir,
    estimate_depth,
    model_path,
)

PAYLOAD = b"not really a model"


@pytest.fixture(autouse=True)
def model_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path / "cache"


def _fake_model(sha: str | None = None) -> ModelFile:
    return ModelFile(
        name="fake.onnx",
        url="https://example.invalid/fake.onnx",
        sha256=sha or hashlib.sha256(PAYLOAD).hexdigest(),
        size_bytes=len(PAYLOAD),
        licence="MIT",
    )


class _FakeSession:
    """Answers like the depth model: nearer (larger) towards the bottom right."""

    calls = 0

    class _Input:
        name = "pixel_values"

    def get_inputs(self) -> list[Any]:
        return [self._Input()]

    def run(self, _outputs: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        _FakeSession.calls += 1
        _, _, height, width = feeds["pixel_values"].shape
        rows, cols = np.mgrid[0:height, 0:width]
        return [((rows / height + cols / width) * 3.0 + 5.0)[None].astype(np.float32)]


def _use_fake_session(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeSession.calls = 0
    monkeypatch.setattr(depth_model, "model_path", lambda **_: Path("model.onnx"))
    monkeypatch.setattr(depth_model, "_session", lambda _path: _FakeSession())


def test_cache_dir_prefers_penpath_cache_dir(model_cache: Path) -> None:
    assert cache_dir() == model_cache


def test_cache_dir_falls_back_to_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PENPATH_CACHE_DIR")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert cache_dir() == tmp_path / "penpath"


def test_model_path_downloads_and_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(depth_model.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(PAYLOAD))
    seen: list[tuple[int, int]] = []
    path = model_path(_fake_model(), progress=lambda done, total: seen.append((done, total)))
    assert path.read_bytes() == PAYLOAD
    assert seen[-1] == (len(PAYLOAD), len(PAYLOAD))
    # Second call uses the cache.
    monkeypatch.setattr(depth_model.urllib.request, "urlopen", None)
    assert model_path(_fake_model()) == path


def test_model_path_rejects_a_bad_checksum(
    monkeypatch: pytest.MonkeyPatch, model_cache: Path
) -> None:
    monkeypatch.setattr(depth_model.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(PAYLOAD))
    with pytest.raises(DepthModelError, match="checksum mismatch"):
        model_path(_fake_model(sha="0" * 64))
    assert not list((model_cache / "models").iterdir())


def test_model_path_reports_a_failed_download(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_a: object, **_k: object) -> None:
        raise OSError("offline")

    monkeypatch.setattr(depth_model.urllib.request, "urlopen", fail)
    with pytest.raises(DepthModelError, match="cannot download"):
        model_path(_fake_model())


def test_model_path_without_download_fails_clearly() -> None:
    with pytest.raises(DepthModelError, match="not downloaded"):
        model_path(_fake_model(), download=False)


def test_missing_onnxruntime_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(DepthModelError, match=r"penpath\[ml\]"):
        depth_model._session(Path("model.onnx"))


@pytest.mark.parametrize("tiles", [False, True])
def test_estimate_depth_returns_0_1_at_image_size(
    monkeypatch: pytest.MonkeyPatch, tiles: bool
) -> None:
    _use_fake_session(monkeypatch)
    depth = estimate_depth(Image.new("RGB", (160, 120), "grey"), tiles=tiles)
    assert depth.shape == (120, 160)
    assert depth.min() >= 0.0
    assert depth.max() <= 1.0
    assert depth[-1, -1] > depth[0, 0]  # the fake's near corner
    assert _FakeSession.calls == (5 if tiles else 1)


def test_tiles_leave_no_seam_on_a_smooth_map(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_fake_session(monkeypatch)
    depth = estimate_depth(Image.new("RGB", (200, 200), "grey"), tiles=True)
    steps = np.abs(np.diff(depth, axis=1))
    assert float(steps.max()) < 0.05


def test_auto_depth_path_is_cached_per_image(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_fake_session(monkeypatch)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), "grey").save(photo)
    image = Image.open(photo)
    first = auto_depth_path(photo, image)
    second = auto_depth_path(photo, image)
    assert first == second
    assert _FakeSession.calls == 1
    assert load_depth(first, (80, 60)).shape == (60, 80)


def test_load_depth_explains_auto_outside_convert() -> None:
    with pytest.raises(DepthMapError, match="resolved by `penpath convert`"):
        load_depth("auto", (10, 10))


def test_depth_command_writes_a_16_bit_map(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_fake_session(monkeypatch)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), "grey").save(photo)
    result = CliRunner().invoke(main, ["depth", str(photo)])
    assert result.exit_code == 0, result.output
    written = Image.open(tmp_path / "photo_depth.png")
    assert written.size == (80, 60)
    assert written.mode.startswith("I")


def test_depth_command_reports_a_missing_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def missing(**_: object) -> np.ndarray:
        raise DepthModelError("making depth maps needs the optional 'ml' extra")

    monkeypatch.setattr("penpath.cli.commands.depth.estimate_depth", lambda *a, **k: missing())
    photo = tmp_path / "photo.png"
    Image.new("RGB", (8, 6), "grey").save(photo)
    result = CliRunner().invoke(main, ["depth", str(photo)])
    assert result.exit_code == 1
    assert "ml' extra" in result.output


def test_convert_resolves_depth_auto(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use_fake_session(monkeypatch)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (80, 60), (90, 90, 90)).save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(output), "--no-vpype", "--paper", "a5",
            "--pfm", "engraving", "-s", "layout=ridge", "-s", "depth=auto",
            "-f", "depth_fade:depth=auto",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert output.exists()
    assert _FakeSession.calls == 1  # one map shared by the filter and the PFM
