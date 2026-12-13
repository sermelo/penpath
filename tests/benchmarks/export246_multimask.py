r"""Export the standard-protocol MobileSAM encoder and multi-mask decoder (#246).

Scratch-venv only (torch + timm are never penpath runtime dependencies):

    uv venv /tmp/torchvenv --python 3.14
    VIRTUAL_ENV=/tmp/torchvenv uv pip install --python /tmp/torchvenv/bin/python \\
        torch timm onnx onnxscript --index-url https://download.pytorch.org/whl/cpu
    /tmp/torchvenv/bin/python tests/benchmarks/export246_multimask.py

Clones the official MobileSAM repo, downloads ``mobile_sam.pt`` (39 MB), and
exports (a) the TinyViT image encoder with a fixed 1024x1024 normalised
input and (b) the SAM mask decoder with ``return_single_mask=False`` so it
returns several whole/part/subpart candidates. Writes both into the penpath
model cache and prints their SHA-256 — those are the checksums pinned in
``core/image/sam_multimask.py``. MobileSAM/SAM are Apache-2.0.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import warnings
from pathlib import Path

import torch
import torch.nn as nn

_REPO = "https://github.com/ChaoningZhang/MobileSAM"
_WEIGHTS_URL = "https://github.com/ChaoningZhang/MobileSAM/raw/master/weights/mobile_sam.pt"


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


class _EncoderWrap(nn.Module):
    """Normalise a 1024x1024 RGB input and run the TinyViT image encoder."""

    def __init__(self, model: nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, batch: torch.Tensor) -> torch.Tensor:
        batch = (batch - self.model.pixel_mean) / self.model.pixel_std
        return self.model.image_encoder(batch)


def main() -> None:
    """Export the encoder and multi-mask decoder, printing their SHA-256."""
    repo_dir = Path("/tmp/opencode/MobileSAM")
    if not (repo_dir / "mobile_sam").exists():
        subprocess.run(["git", "clone", "--depth", "1", _REPO, str(repo_dir)], check=True)
    weights_path = repo_dir / "weights" / "mobile_sam.pt"
    if not weights_path.exists():
        subprocess.run(["wget", "-q", "-O", str(weights_path), _WEIGHTS_URL], check=True)

    sys.path.insert(0, str(repo_dir))
    from mobile_sam import sam_model_registry

    sam = sam_model_registry["vit_t"](checkpoint=str(weights_path))

    out_dir = _cache_models_dir()
    encoder_path = out_dir / "mobile-sam-encoder-std.onnx"
    wrapped = _EncoderWrap(sam)
    dummy = torch.randn(1, 3, 1024, 1024) * 60 + 128
    torch.onnx.export(
        wrapped,
        dummy,
        str(encoder_path),
        input_names=["image"],
        output_names=["image_embeddings"],
        opset_version=16,
        dynamo=False,
    )

    from mobile_sam.utils.onnx import SamOnnxModel

    decoder = SamOnnxModel(model=sam, return_single_mask=False)
    embed_dim = sam.prompt_encoder.embed_dim
    embed_size = sam.prompt_encoder.image_embedding_size
    dummy_inputs = {
        "image_embeddings": torch.randn(1, embed_dim, *embed_size),
        "point_coords": torch.randint(0, 1024, (1, 5, 2), dtype=torch.float),
        "point_labels": torch.randint(0, 4, (1, 5), dtype=torch.float),
        "mask_input": torch.randn(1, 1, *[4 * x for x in embed_size]),
        "has_mask_input": torch.tensor([1], dtype=torch.float),
        "orig_im_size": torch.tensor([1500, 2250], dtype=torch.float),
    }
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=torch.jit.TracerWarning)
        warnings.filterwarnings("ignore", category=UserWarning)
        torch.onnx.export(
            decoder,
            tuple(dummy_inputs.values()),
            str(out_dir / "mobile-sam-decoder-multi.onnx"),
            export_params=True,
            verbose=False,
            opset_version=16,
            do_constant_folding=True,
            input_names=list(dummy_inputs.keys()),
            output_names=["masks", "iou_predictions", "low_res_masks"],
            dynamic_axes={"point_coords": {1: "num_points"}, "point_labels": {1: "num_points"}},
            dynamo=False,
        )

    for path in (encoder_path, out_dir / "mobile-sam-decoder-multi.onnx"):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sys.stderr.write(f"{path.name}  {path.stat().st_size} bytes  sha256={digest}\n")


if __name__ == "__main__":
    main()
