"""Cancelling a running conversion through the reporter (#334)."""

from __future__ import annotations

import subprocess
import sys
import time
from io import StringIO
from pathlib import Path

import pytest
from PIL import Image
from rich.console import Console

import penpath
from penpath.cli.progress import StageReporter
from penpath.core import Cancelled, draw_project, prepare_images
from penpath.core.cancel import cancel_scope, check_cancelled, is_cancelled
from penpath.core.convert import _NULL_REPORTER
from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ImageRef, Paper, Pen, Project, make_pfm_settings
from penpath.core.output import vpype as vpype_module

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"

STAGES = [
    "Loading image",
    "Downscaling image",
    "Applying filters",
    "Generating lines (PFM)",
    "Optimizing geometry",
]


class CancellingReporter:
    """Record stages and ask to stop after ``after`` finished stages.

    With ``polls`` set, it instead stops once ``cancelled()`` has been asked
    that many times inside the stage named ``during``: proof that the stage's
    own loops poll it.
    """

    def __init__(self, after: int | None = None, *, during: str = "", polls: int = 0) -> None:
        self.after = after
        self.during = during
        self.polls = polls
        self.starts: list[str] = []
        self.finishes = 0
        self.asked_during = 0

    def start(self, name: str) -> None:
        """Record a stage start."""
        self.starts.append(name)

    def finish(self) -> None:
        """Record a stage finish."""
        self.finishes += 1

    def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
        """Ignore messages."""

    def set_total_stages(self, total: int) -> None:
        """Ignore the stage count."""

    def cancelled(self) -> bool:
        """Stop after the configured number of stages or polls."""
        if self.after is not None:
            return self.finishes >= self.after
        if self.starts and self.starts[-1] == self.during and self.finishes < len(self.starts):
            self.asked_during += 1
            return self.asked_during >= self.polls
        return False


def _project(output_path: Path) -> Project:
    """A small, deterministic single-pen project on a fixture image."""
    filters = FilterPipeline()
    filters.add_step("grayscale", method="luminance")
    return Project(
        image=ImageRef(path=CIRCLE, filters=filters),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pen=Pen(name="fine", width_mm=0.3, color="#000000"),
        pfm=make_pfm_settings("sketch_lines", SketchLinesSettings(seed=42)),
        output_path=output_path,
    )


@pytest.mark.parametrize("after", range(len(STAGES)))
def test_draw_project_stops_after_n_stages(tmp_path: Path, after: int) -> None:
    """A reporter that cancels after N stages: stage N+1 never starts."""
    reporter = CancellingReporter(after)

    with pytest.raises(Cancelled):
        draw_project(_project(tmp_path / "out.svg"), max_resolution_px=64, reporter=reporter)

    assert reporter.finishes == after
    assert reporter.starts == STAGES[:after]
    assert list(tmp_path.iterdir()) == []


def test_cancel_during_the_last_stage_returns_nothing(tmp_path: Path) -> None:
    """Cancelling as the last stage finishes still raises: no drawing comes back."""
    reporter = CancellingReporter(len(STAGES))

    with pytest.raises(Cancelled):
        draw_project(_project(tmp_path / "out.svg"), max_resolution_px=64, reporter=reporter)

    assert reporter.starts == STAGES


def test_pfm_loop_polls_inside_the_stage(tmp_path: Path) -> None:
    """The PFM's own loop stops the run before its stage finishes."""
    reporter = CancellingReporter(during="Generating lines (PFM)", polls=5)

    with pytest.raises(Cancelled):
        draw_project(_project(tmp_path / "out.svg"), max_resolution_px=64, reporter=reporter)

    assert reporter.starts[-1] == "Generating lines (PFM)"
    assert reporter.finishes == len(reporter.starts) - 1
    assert reporter.asked_during == 5


def test_prepare_images_stops_after_n_stages() -> None:
    """prepare_images honours the reporter too."""
    reporter = CancellingReporter(1)

    with pytest.raises(Cancelled):
        prepare_images(_project(Path("unused.svg")), max_resolution_px=64, reporter=reporter)

    assert reporter.starts == ["Loading image"]


def test_to_svg_cancelled_writes_no_file(tmp_path: Path) -> None:
    """A cancelled export leaves no file, and an existing file untouched."""
    drawing = draw_project(_project(tmp_path / "out.svg"), max_resolution_px=64)
    fresh = tmp_path / "fresh.svg"
    existing = tmp_path / "existing.svg"
    existing.write_text("old", encoding="utf-8")

    for path in (fresh, existing):
        with pytest.raises(Cancelled):
            drawing.to_svg(path, use_vpype=False, reporter=CancellingReporter(0))

    assert not fresh.exists()
    assert existing.read_text(encoding="utf-8") == "old"


def test_api_convert_cancelled_writes_no_output(tmp_path: Path) -> None:
    """penpath.convert(output=...) writes nothing when cancelled mid-run."""
    output = tmp_path / "out.svg"

    with pytest.raises(penpath.Cancelled):
        penpath.convert(
            CIRCLE,
            pfm="sketch_lines",
            output=output,
            max_resolution_px=64,
            reporter=CancellingReporter(3),
        )

    assert not output.exists()


def test_reporter_without_cancelled_never_cancels(tmp_path: Path) -> None:
    """A reporter written before cancelled() existed still converts."""

    class OldReporter:
        def start(self, name: str) -> None:
            """Ignore."""

        def finish(self) -> None:
            """Ignore."""

        def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
            """Ignore."""

        def set_total_stages(self, total: int) -> None:
            """Ignore."""

    drawing = draw_project(
        _project(tmp_path / "out.svg"),
        max_resolution_px=64,
        reporter=OldReporter(),  # type: ignore[arg-type]
    )

    assert drawing.strokes_by_pen[0]


def test_null_and_cli_reporters_never_cancel() -> None:
    """The default reporters return False."""
    assert _NULL_REPORTER.cancelled() is False
    assert StageReporter(Console(file=StringIO())).cancelled() is False


def test_check_cancelled_outside_a_scope_does_nothing() -> None:
    """PFMs called directly (no conversion running) are never stopped."""
    check_cancelled()
    assert is_cancelled() is False


def test_scopes_nest_and_restore() -> None:
    """An inner scope replaces the check; leaving it restores the outer one."""
    with cancel_scope(CancellingReporter(0)):
        assert is_cancelled()
        with cancel_scope(CancellingReporter(1)):
            assert not is_cancelled()
        with cancel_scope(None):
            assert is_cancelled()
        with pytest.raises(Cancelled):
            check_cancelled()
    assert not is_cancelled()


def test_pfm_called_directly_with_a_scope_stops() -> None:
    """A PFM run inside a cancelled scope raises from its loop."""
    from penpath.core.drawing.pfm_sketch_lines import sketch_lines

    image = Image.open(CIRCLE).convert("L").resize((64, 64))
    with cancel_scope(CancellingReporter(0)), pytest.raises(Cancelled):
        sketch_lines(image, SketchLinesSettings(seed=1))


class TestRunCancellable:
    """The vpype runner kills its subprocess on a cancel."""

    def test_returns_stdout(self) -> None:
        """A normal run returns the command's stdout."""
        out = vpype_module._run_cancellable([sys.executable, "-c", "print('hi', end='')"])
        assert out == b"hi"

    def test_failure_raises_called_process_error(self) -> None:
        """A non-zero exit keeps stderr on the error."""
        cmd = [sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"]
        with pytest.raises(subprocess.CalledProcessError) as info:
            vpype_module._run_cancellable(cmd)
        assert info.value.returncode == 3
        assert info.value.stderr == b"bad"

    def test_cancel_kills_the_process(self) -> None:
        """A cancel stops a long run within a poll or two."""
        started = time.monotonic()
        with cancel_scope(CancellingReporter(0)), pytest.raises(Cancelled):
            vpype_module._run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"])
        assert time.monotonic() - started < 10
