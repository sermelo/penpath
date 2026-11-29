"""``penpath convert --outline-method``."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image, ImageDraw

from penpath.cli.main import main
from penpath.core.models import ImageRef


def _image(path: Path) -> Path:
    image = Image.new("RGB", (120, 120), "white")
    ImageDraw.Draw(image).ellipse((25, 25, 95, 95), fill="black")
    image.save(path)
    return path


def test_outline_method_defaults_to_canny() -> None:
    assert ImageRef.model_fields["outline_method"].default == "canny"


def test_convert_with_fdog_key_layer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import penpath.core.convert as convert_module
    from penpath.core.drawing.key_layer import key_layer_strokes

    seen: list[str] = []

    def spy(image: Image.Image, method: str = "canny") -> list[object]:
        seen.append(method)
        return key_layer_strokes(image, method)  # type: ignore[arg-type]

    monkeypatch.setattr(convert_module, "key_layer_strokes", spy)
    source = _image(tmp_path / "disc.png")
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(source), "-o", str(output), "--no-vpype", "--pfm", "hatch",
            "--key-layer", "--outline-method", "fdog",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert output.exists()
    assert seen == ["fdog"]


def test_convert_rejects_an_unknown_method(tmp_path: Path) -> None:
    source = _image(tmp_path / "disc.png")
    result = CliRunner().invoke(
        main, ["convert", str(source), "-o", str(tmp_path / "o.svg"), "--outline-method", "x"]
    )
    assert result.exit_code == 2
