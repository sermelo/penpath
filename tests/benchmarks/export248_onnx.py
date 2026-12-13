r"""Export torchvision's segmentation weights to ONNX in the penpath cache (#248).

Scratch-venv only (torch is never a penpath runtime dependency):

    uv venv /tmp/torchvenv --python 3.14
    VIRTUAL_ENV=/tmp/torchvenv uv pip install --python /tmp/torchvenv/bin/python \\
        torch torchvision onnx onnxscript --index-url https://download.pytorch.org/whl/cpu
    /tmp/torchvenv/bin/python tests/benchmarks/export248_onnx.py

Downloads the official ``download.pytorch.org`` checkpoints (hash-checked
by torchvision), exports dynamic-axis ONNX (opset 17, legacy exporter),
and writes ``lraspp.onnx`` / ``deeplabv3mv3.onnx`` into the penpath model
cache (``$PENPATH_CACHE_DIR`` else ``$XDG_CACHE_HOME/penpath`` else
``~/.cache/penpath``, under ``models/``). Prints each file's SHA-256 —
those are the checksums pinned in ``core/image/semantic_segment.py``.
Hosting the exports as a penpath release asset replaces this script if
#248 is kept.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import torch
import torch.nn as nn
from torchvision.models.segmentation import (
    DeepLabV3_MobileNet_V3_Large_Weights,
    LRASPP_MobileNet_V3_Large_Weights,
    deeplabv3_mobilenet_v3_large,
    lraspp_mobilenet_v3_large,
)


class _Wrap(nn.Module):
    """Segmentation dict output -> plain logits tensor."""

    def __init__(self, model: nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, batch: torch.Tensor) -> torch.Tensor:
        result = self.model(batch)
        return result["out"]  # type: ignore[return-value]


def _cache_models_dir() -> Path:
    override = os.environ.get("PENPATH_CACHE_DIR")
    if override:
        base = Path(override)
    elif os.environ.get("XDG_CACHE_HOME"):
        base = Path(os.environ["XDG_CACHE_HOME"]) / "penpath"
    else:
        base = Path.home() / ".cache" / "penpath"
    models = base / "models"
    models.mkdir(parents=True, exist_ok=True)
    return models


def main() -> None:
    """Export both models and print their SHA-256 checksums."""
    models = [
        (
            "lraspp",
            lraspp_mobilenet_v3_large,
            LRASPP_MobileNet_V3_Large_Weights.COCO_WITH_VOC_LABELS_V1,
        ),
        (
            "deeplabv3mv3",
            deeplabv3_mobilenet_v3_large,
            DeepLabV3_MobileNet_V3_Large_Weights.COCO_WITH_VOC_LABELS_V1,
        ),
    ]
    out_dir = _cache_models_dir()
    for name, builder, weights in models:
        wrapped = _Wrap(builder(weights=weights).eval())
        dummy = torch.randn(1, 3, 480, 640)
        path = out_dir / f"{name}.onnx"
        torch.onnx.export(
            wrapped,
            dummy,
            str(path),
            input_names=["input"],
            output_names=["logits"],
            dynamic_axes={
                "input": {0: "batch", 2: "h", 3: "w"},
                "logits": {0: "batch", 2: "h", 3: "w"},
            },
            opset_version=17,
            dynamo=False,
        )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sys.stderr.write(f"{name}.onnx  {path.stat().st_size} bytes  sha256={digest}\n")


if __name__ == "__main__":
    main()
