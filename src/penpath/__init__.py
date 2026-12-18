"""penpath - Turn images into pen plotter paths from Python or the command line."""

__version__ = "0.3.0"
__author__ = "Sergio Merino"
__email__ = "sergio.merino.a@gmail.com"

from penpath.cli.main import main  # ruff: ignore[unsorted-imports]
from penpath.api import (
    EvaluationResult,
    GcodeResult,
    convert,
    evaluate,
    gcode,
    preview,
)
from penpath.core import Cancelled, Drawing, PreparedImages, apply_filters, prepare_images

__all__ = [
    "Cancelled",
    "Drawing",
    "EvaluationResult",
    "GcodeResult",
    "PreparedImages",
    "apply_filters",
    "convert",
    "evaluate",
    "gcode",
    "main",
    "prepare_images",
    "preview",
]
