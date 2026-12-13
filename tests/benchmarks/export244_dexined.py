r"""Export the official DexiNed weights to ONNX in the penpath cache (#244).

Scratch-venv only (torch is never a penpath runtime dependency):

    uv venv /tmp/torchvenv --python 3.14
    VIRTUAL_ENV=/tmp/torchvenv uv pip install --python /tmp/torchvenv/bin/python \\
        torch onnx onnxscript --index-url https://download.pytorch.org/whl/cpu
    /tmp/torchvenv/bin/python tests/benchmarks/export244_dexined.py

Fetches the architecture from ``xavysp/DexiNed`` (MIT) and the BIPED-epoch-10
checkpoint from ``kornia/dexined`` (MIT, ``DexiNed_BIPED_10.pth``), exports a
dynamic-axis fp32 ONNX whose output is already sigmoid (edge probability
0-1), and writes ``dexined.onnx`` into the penpath model cache. Prints its
SHA-256 — that is the checksum pinned in
``core/drawing/learned_edges.py`` (``DEXINED_SHA256``). The input contract is
BGR float with mean ``[103.939, 116.779, 123.68]`` subtracted (no /255),
H and W multiples of 16. Hosting the export as a penpath release asset
replaces this script if #244 is kept.
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

import torch
import torch.nn as nn

_MODEL_URL = "https://raw.githubusercontent.com/xavysp/DexiNed/master/model.py"
_WEIGHTS_URL = "https://huggingface.co/kornia/dexined/resolve/main/DexiNed_BIPED_10.pth"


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


class _Wrap(nn.Module):
    """DexiNed returns 7 outputs; expose only the fused one, sigmoided."""

    def __init__(self, model: nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, batch: torch.Tensor) -> torch.Tensor:
        return torch.sigmoid(self.model(batch)[-1])


def _load_module(name: str, source: str) -> object:
    import importlib.util

    spec = importlib.util.spec_from_loader(name, loader=None)
    if spec is None:
        raise RuntimeError("cannot create module spec")
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, name, "exec"), module.__dict__)
    return module


def main() -> None:
    """Export DexiNed and print the ONNX SHA-256."""
    model_source = urllib.request.urlopen(_MODEL_URL, timeout=60).read().decode()
    module = _load_module("dexined_model", model_source)
    model = module.DexiNed()  # type: ignore[attr-defined]

    weights_path = Path("/tmp/opencode/dexined/DexiNed_BIPED_10.pth")
    if not weights_path.exists():
        weights_path.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(_WEIGHTS_URL, weights_path)
    model.load_state_dict(torch.load(weights_path, map_location="cpu"), strict=True)
    model.eval()

    wrapped = _Wrap(model)
    dummy = torch.randn(1, 3, 352, 496)
    out = _cache_models_dir() / "dexined.onnx"
    torch.onnx.export(
        wrapped,
        dummy,
        str(out),
        input_names=["input"],
        output_names=["edges"],
        dynamic_axes={
            "input": {0: "batch", 2: "h", 3: "w"},
            "edges": {0: "batch", 2: "h", 3: "w"},
        },
        opset_version=17,
        dynamo=False,
    )
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    sys.stderr.write(f"dexined.onnx  {out.stat().st_size} bytes  sha256={digest}\n")


if __name__ == "__main__":
    main()
