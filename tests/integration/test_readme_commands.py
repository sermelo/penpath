"""Guard: every ``penpath`` command in the README, the cookbook and the AI skill must still run.

The files are read from the repository root. Only top-level commands in fenced
``bash`` blocks are extracted; indented lines belong to shell examples such as
the ``for`` loop and are out of scope, as are the pip/uv/git install lines and
``bash scripts/nightly.sh`` (they are not ``penpath`` commands). Commands piped
to ``jq`` are the one explicit skip: jq is an external tool we do not install.

This guard proves the documented commands run and write their outputs; it is
not an image-quality check. The synthetic fixture is deliberately small and
the working resolution is capped on purpose: ``convert`` gets 160 px unless
the README already sets a cap, and ``compare`` is capped at 1 px because its
catalog includes the slow ``squiggly`` preset that ignores larger caps. The
contact sheet's drawing quality is covered by its own tests. vpype stays on
PATH so the default export path is exercised too; no README example is edited.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import shutil
from pathlib import Path
from typing import NamedTuple

import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ImageRef, Paper, Pen, Project, SketchLinesPFM
from penpath.core.project import save_yaml

_README = Path(__file__).resolve().parents[2] / "README.md"
_COOKBOOK = _README.parent / "docs" / "COOKBOOK.md"
_SKILL_DIR = _README.parent / "skills" / "penpath"
# SKILL.md first: it makes the drawing.svg the references use. Sorting whole paths
# would put it last on Windows, where they compare without case.
_SKILL = [
    _SKILL_DIR / "SKILL.md",
    *sorted((_SKILL_DIR / "references").glob("*.md"), key=lambda path: path.name),
]


# Each group runs in its own workspace, in reading order.
_DOCS = {"readme": (_README,), "cookbook": (_COOKBOOK,), "ai skill": tuple(_SKILL)}


def _commands_in(docs: tuple[Path, ...]) -> list[str]:
    """Commands from each document, in reading order."""
    return [command for doc in docs for command in _bash_commands(doc.read_text(encoding="utf-8"))]


def _documented_commands() -> list[str]:
    """Commands from every document, in the order of ``_DOCS``."""
    return [command for docs in _DOCS.values() for command in _commands_in(docs)]


# Only commands that need an external tool, a download, a window or a person to
# answer are skipped.
# The keys are normalised shlex output, so prose edits and trailing comments do
# not create drift. Any other new ``penpath`` command is run and must exit 0.
_SKIPPED: dict[str, str] = {
    "penpath gui photo.jpg": "opens a window",
    "penpath machine new": "asks questions; tests/unit/cli/test_machine.py answers them",
    "penpath suggest photo.jpg": "downloads both background-removal models (355 MB)",
    "penpath evaluate photo.jpg photo_plot.svg --json | jq {likeness, masked_likeness}": (
        "jq is an external tool"
    ),
    "penpath depth face.jpg -o face_depth.png --tiles": "downloads the 99 MB depth model",
    "penpath convert face.jpg -o face.svg --pfm flow_hatch -f depth_fade:depth=auto": (
        "downloads the 99 MB depth model"
    ),
    "penpath convert face.jpg -o relief.svg --pfm relief "
    "-s depth=auto -s detail=2 -s spacing=1.5": "downloads the 99 MB depth model",
    "penpath cutout family.jpg": "downloads the 176 MB background-removal model",
    "penpath convert thumbnail.jpg -o drawing.svg --pfm flow_hatch --upscale": (
        "downloads the 5 MB upscaling model"
    ),
    "penpath upscale thumbnail.jpg": "downloads the 5 MB upscaling model",
    "penpath cutout dog.jpg --subject any": "downloads the 179 MB background-removal model",
    "penpath convert family.jpg -o family.svg --remove-background": (
        "downloads the 176 MB background-removal model"
    ),
    "penpath convert family.jpg -o family.svg --pfm flow_hatch -f soft_background:mask=people": (
        "downloads the 176 MB background-removal model"
    ),
    "penpath convert family.jpg -o family.svg --pfm flow_hatch --background-density 0.5 "
    "--background-subject people": ("downloads the 176 MB background-removal model"),
    "penpath convert family.jpg -o family.svg --pfm flow_hatch --background-pen 0.3,#8a8a8a "
    "--subject-outline --background-subject people": (
        "downloads the 176 MB background-removal model"
    ),
    "penpath convert family.jpg -o family.svg --pfm flow_hatch --background-pfm stipple "
    "--background-gap 2 --background-subject people": (
        "downloads the 176 MB background-removal model"
    ),
    "penpath convert owl.jpg -o owl.svg --pfm patch_hatch -f soft_background:mask=any": (
        "downloads the 179 MB background-removal model"
    ),
    "penpath convert family.jpg -o family.svg --pfm flow_hatch -f "
    "soft_background:mask=people,strength=0.7,blur=6": (
        "downloads the 176 MB background-removal model"
    ),
    "penpath convert owl.jpg -o owl.svg --pfm flow_hatch -f "
    "soft_background:mask=any,strength=0.8,contrast=0.5,floor=0.1": (
        "downloads the 179 MB background-removal model"
    ),
    "penpath convert dog.jpg -o dog.svg -f soft_background:mask=any,strength=0.7,blur=6": (
        "downloads the 179 MB background-removal model"
    ),
    "penpath convert family.jpg -o family.svg --pfm hatch -f "
    "vignette:mode=subject,mask=people,strength=0.8": (
        "downloads the 176 MB background-removal model"
    ),
}

_CONVERT_MAX_RESOLUTION_PX = 160
_COMPARE_MAX_RESOLUTION_PX = 1
_SEED_WIDTH_PX = 32
_SEED_HEIGHT_PX = 24

_REDIRECT = re.compile(r"^(?P<fd>2)?(?P<op>>>|>)(?P<target>.*)$")
_VALUE_OPTIONS = frozenset(
    {
        "-o",
        "--output",
        "-p",
        "--project",
        "-f",
        "--filter",
        "-s",
        "--pfm-setting",
        "--pen",
        "--palette",
        "--paper",
        "--max-coverage",
        "--auto-levels-clip",
        "--tone-feedback",
        "--pfm",
        "--style",
        "--max-resolution",
        "--background-threshold",
        "--background-method",
        "--saturation",
        "--dpi",
        "--px-per-mm",
        "--config",
        "-c",
        "--vpype-path",
        "--profile",
        "--profiles",
        "--place",
        "--at",
        "--format",
        "--fit",
        "--margin",
    }
)


class ParsedCommand(NamedTuple):
    """One README command split into CLI arguments and shell redirections."""

    text: str
    argv: list[str]
    stdout_to: str | None
    stderr_to: str | None


def _bash_commands(text: str) -> list[str]:
    """Return top-level ``penpath`` commands from fenced bash blocks.

    Backslash continuations are joined. Leading whitespace is significant: an
    indented command is part of a shell example, not a standalone command.
    """
    commands: list[str] = []
    in_bash = False
    pending: list[str] = []
    for line in text.splitlines():
        if not in_bash:
            if line.strip() == "```bash":
                in_bash = True
            continue
        if line.strip() == "```":
            if pending:
                commands.append(" ".join(pending))
                pending = []
            in_bash = False
            continue
        if not line.strip() or (not line.startswith("penpath") and not pending):
            continue
        piece = line.strip()
        if piece.endswith("\\"):
            pending.append(piece[:-1].rstrip())
            continue
        pending.append(piece)
        commands.append(" ".join(pending))
        pending = []
    return commands


def _normalize(command: str) -> str:
    """Join shlex tokens so whitespace and trailing comments do not affect keys."""
    return " ".join(shlex.split(command, comments=True))


def _parse(command: str) -> ParsedCommand:
    """Strip the leading ``penpath`` and any shell redirections from a command."""
    tokens = shlex.split(command, comments=True)
    assert tokens and tokens[0] == "penpath", command
    argv: list[str] = []
    stdout_to: str | None = None
    stderr_to: str | None = None
    index = 1
    while index < len(tokens):
        token = tokens[index]
        match = _REDIRECT.match(token)
        if match:
            target = match.group("target")
            if not target:
                index += 1
                target = tokens[index]
            if match.group("fd") == "2":
                stderr_to = target
            else:
                stdout_to = target
        else:
            argv.append(token)
        index += 1
    return ParsedCommand(command, argv, stdout_to, stderr_to)


def _cap_resolution(parsed: ParsedCommand) -> ParsedCommand:
    """Cap the working resolution for commands that accept ``--max-resolution``.

    Commands that already set the flag keep their README value; other commands
    are passed through unchanged.
    """
    argv = list(parsed.argv)
    if argv[0] == "convert" and "--max-resolution" not in argv:
        argv[1:1] = ["--max-resolution", str(_CONVERT_MAX_RESOLUTION_PX)]
    elif argv[0] == "compare":
        if "--max-resolution" in argv:
            index = argv.index("--max-resolution")
            argv[index + 1] = str(_COMPARE_MAX_RESOLUTION_PX)
        else:
            argv[1:1] = ["--max-resolution", str(_COMPARE_MAX_RESOLUTION_PX)]
    return ParsedCommand(parsed.text, argv, parsed.stdout_to, parsed.stderr_to)


def _positionals(argv: list[str]) -> list[str]:
    """Return positional arguments, skipping values consumed by options."""
    values: list[str] = []
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in _VALUE_OPTIONS:
            index += 2
        elif token.startswith("-"):
            index += 1
        else:
            values.append(token)
            index += 1
    return values


def _expected_output(parsed: ParsedCommand) -> str | None:
    """Return the file a command names, or None if it names no output file."""
    if parsed.stdout_to:
        return parsed.stdout_to.removeprefix("~/")
    for option in ("-o", "--output"):
        if option in parsed.argv:
            return parsed.argv[parsed.argv.index(option) + 1]
    values = _positionals(parsed.argv)
    if not values:
        return None
    if parsed.argv[0] == "convert":
        if "--project" in parsed.argv or "-p" in parsed.argv:
            return None
        if len(values) > 1:
            return values[1]
        return f"{Path(values[0]).stem}_plot.svg"
    if parsed.argv[0] == "gcode":
        return str(Path(values[0]).with_suffix(".gcode"))
    return None


def _seed_workspace(work: Path) -> None:
    """Create the small fixtures the README commands refer to."""
    image = Image.new("RGB", (_SEED_WIDTH_PX, _SEED_HEIGHT_PX), "white")
    pixels = image.load()
    for y in range(_SEED_HEIGHT_PX):
        for x in range(_SEED_WIDTH_PX):
            value = int(255 * (1 - (x + y) / (_SEED_WIDTH_PX + _SEED_HEIGHT_PX)))
            if 8 < x < 24 and 5 < y < 19:
                value = int(value * 0.3)
            pixels[x, y] = (value, value, value)
    source = work / "seed.jpg"
    image.save(source, format="JPEG")
    for name in ("photo.jpg", "cathedral.jpg", "input.jpg", "face.jpg", "engraving.png"):
        shutil.copyfile(source, work / name)
    # What `penpath cutout` writes: the subject on a transparent background.
    cutout = image.convert("RGBA")
    cutout.putalpha(Image.new("L", image.size, 0))
    cutout.paste(image.crop((30, 20, 90, 70)), (30, 20))
    cutout.save(work / "family_cutout.png")
    # Depth map for the depth examples: the dark square is the near subject.
    depth = Image.new("L", (120, 90), 0)
    depth.paste(255, (30, 20, 90, 70))
    depth.save(work / "face_depth.png")
    reference = work / "tests" / "fixtures" / "images" / "reference"
    reference.mkdir(parents=True)
    for name in ("photo.jpg", "santa.jpg"):
        shutil.copyfile(source, reference / name)
    colour = work / "tests" / "fixtures" / "images" / "colour"
    colour.mkdir(parents=True)
    shutil.copyfile(source, colour / "christmas_tree.jpg")
    source.unlink()

    for name, output in (
        ("my_project.yaml", "plot.svg"),
        ("portrait.yaml", "portrait.svg"),
        ("batch.yaml", "batch.svg"),
    ):
        project = Project(
            image=ImageRef(path=Path("photo.jpg"), filters=FilterPipeline(), dpi=300),
            paper=Paper(name="a4", width_mm=210.0, height_mm=297.0),
            pen=Pen(name="fine", width_mm=0.3),
            pfm=SketchLinesPFM(settings=SketchLinesSettings(seed=42)),
            output_path=Path(output),
        )
        save_yaml(project, work / name)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An isolated working directory: no repo files or developer config are touched."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("EDITOR", "true")
    _seed_workspace(tmp_path)
    return tmp_path


def _pregenerate(runner: CliRunner) -> None:
    """Create the SVGs the README reuses before the commands that consume them."""
    for argv in (
        ["convert", "photo.jpg", "-o", "plot.svg", "--quiet"],
        ["convert", "photo.jpg", "-o", "card.svg", "--paper", "170x170", "--quiet"],
        [
            "convert",
            "photo.jpg",
            "-o",
            "palette_plot.svg",
            "--palette",
            "stabilo_88",
            "-s",
            "seed=42",
            "--quiet",
        ],
    ):
        result = runner.invoke(main, argv)
        assert result.exit_code == 0, f"fixture setup failed: {argv}\n{result.output}"


@pytest.mark.parametrize(
    ("group", "at_least"), [("readme", 15), ("cookbook", 60), ("ai skill", 20)]
)
def test_readme_commands_run(workspace: Path, group: str, at_least: int) -> None:
    """Every non-skipped ``penpath`` command in the docs and the AI skill must exit 0.

    This proves command parsing and plumbing, not image quality, so the
    working resolution is capped on the commands that accept it.
    """
    runner = CliRunner()
    _pregenerate(runner)

    commands = _commands_in(_DOCS[group])
    assert commands, f"No penpath commands found in {group}"

    executed = 0
    for command in commands:
        if _normalize(command) in _SKIPPED:
            continue
        parsed = _cap_resolution(_parse(command))
        result = runner.invoke(main, parsed.argv)
        assert result.exit_code == 0, f"README command failed: {command}\n{result.output}"
        if parsed.stdout_to is not None:
            # "~/..." targets (a user's profiles file) land in the workspace too
            target = workspace / parsed.stdout_to.removeprefix("~/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(result.stdout, encoding="utf-8")
        if parsed.stderr_to is not None:
            (workspace / parsed.stderr_to).write_text(result.stderr, encoding="utf-8")
        output = _expected_output(parsed)
        if output is not None:
            assert (workspace / output).is_file(), f"README command wrote no {output}: {command}"
        executed += 1
    assert executed > at_least


def test_pen_width_previews_are_distinct() -> None:
    """The fine, medium and bold previews must render as three different rasters.

    At low preview resolution 0.3 mm and 0.5 mm strokes both round to one pixel,
    so fine and medium look identical even though the SVGs differ. The gallery
    renders these three at 3.2 px/mm to keep the widths visible.
    """
    gallery = _README.parent / "docs" / "images" / "pens"
    digests = {
        hashlib.sha256((gallery / f"pen_{width}_plot.png").read_bytes()).digest()
        for width in ("fine", "medium", "bold")
    }
    assert len(digests) == 3, "pen width previews collapsed; regenerate at --px-per-mm 3.2"


class TestReadmeCommandParsing:
    """Unit checks for the extraction and redirect handling used by the guard."""

    def test_extracts_top_level_commands_joins_continuations(self) -> None:
        text = "\n".join(
            [
                "```bash",
                "pip install penpath",
                "penpath convert photo.jpg -o art.svg \\",
                '  -f grayscale --pen "0.4,#000000,fineliner"',
                "for img in photos/*.jpg; do",
                '  penpath convert "$img" -o out.svg',
                "done",
                "```",
                "```yaml",
                "penpath convert ignored.yaml",
                "```",
            ]
        )
        commands = _bash_commands(text)
        assert len(commands) == 1
        assert _parse(commands[0]).argv == [
            "convert",
            "photo.jpg",
            "-o",
            "art.svg",
            "-f",
            "grayscale",
            "--pen",
            "0.4,#000000,fineliner",
        ]

    def test_normalize_keeps_quoted_hash_and_drops_trailing_comment(self) -> None:
        command = 'penpath preview plot.svg -o preview.png --paper-color "#FFFDD0"  # cream'
        assert _normalize(command) == (
            "penpath preview plot.svg -o preview.png --paper-color #FFFDD0"
        )

    def test_parse_strips_stdout_redirect_and_comment(self) -> None:
        parsed = _parse(
            "penpath gcode plot.svg --profile generic --dry-run > plot.gcode  # write it"
        )
        assert parsed.argv == ["gcode", "plot.svg", "--profile", "generic", "--dry-run"]
        assert parsed.stdout_to == "plot.gcode"
        assert parsed.stderr_to is None

    def test_parse_strips_stderr_redirect(self) -> None:
        parsed = _parse("penpath convert photo.jpg 2>convert.log")
        assert parsed.argv == ["convert", "photo.jpg"]
        assert parsed.stderr_to == "convert.log"
        assert parsed.stdout_to is None

    def test_expected_output_covers_named_default_and_redirected_files(self) -> None:
        assert _expected_output(_parse("penpath convert input.jpg output.svg")) == "output.svg"
        assert _expected_output(_parse("penpath convert input.jpg -o output.svg")) == "output.svg"
        assert _expected_output(_parse("penpath convert input.jpg")) == "input_plot.svg"
        assert _expected_output(_parse("penpath evaluate photo.jpg plot.svg")) is None
        assert _expected_output(_parse("penpath gcode plot.svg --profile generic")) == "plot.gcode"

    def test_skip_list_is_external_only_and_matches_the_readme(self) -> None:
        normalized = {_normalize(command) for command in _documented_commands()}
        assert set(_SKIPPED) <= normalized, "Stale README skip entry; remove it"
        words = (
            "jq",
            "depth",
            "cutout",
            "remove-background",
            "mask=people",
            "mask=any",
            "background-subject people",
            "upscale",
            "penpath gui",  # opens a window
            "penpath suggest",  # uses the cutout models; CLI.md's --no-models example runs
        )
        asks = {"penpath machine new"}  # only without answers: with --set it must run
        assert all(any(word in key for word in words) for key in set(_SKIPPED) - asks)
