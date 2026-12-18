#!/usr/bin/env python3
r"""Run the penpath CLI end to end on awkward paths and check the output bytes.

CI runs this on Linux, Windows and macOS (#235, #326). It needs only the
standard library, so it can drive any penpath install: the repo's own
environment (the default, ``python -m penpath`` with this interpreter) or a
built wheel in a fresh venv (``--penpath venv/bin/penpath`` or
``venv\Scripts\penpath.exe``).

What it checks:

- ``--version`` and ``python -m penpath --version`` work.
- ``convert`` (through vpype), ``convert --project`` and ``gcode`` run on a
  copy of a fixture in a folder whose name has spaces and non-ASCII letters
  (``smoke dir ñ/foto ñ 写真.png``), and write their outputs there.
- Every command runs with a legacy console encoding (``PYTHONIOENCODING=cp1252``,
  ``PYTHONUTF8=0``), so the ``✓ SVG saved to: ...`` lines must not crash.
- The SVG and G-code bytes match the Linux reference in ``EXPECTED``: the
  output is identical on every OS and does not depend on the path. The
  reference SVG is the vpype-optimised one, so a run that silently fell back
  to direct export fails too.
- ``--isolated-path`` drops from ``PATH`` the penpath executable's folder and
  every folder holding vpype, as when the venv is not activated: vpype must
  then be found next to the interpreter.
- ``--ml`` also runs ``cutout`` (U2-Net and MobileSAM), ``depth``, ``erase``,
  ``upscale`` and ``convert -f depth_fade:depth=auto`` on the same awkward
  paths, then repeats ``cutout`` with ``--no-download`` to prove the cached
  model is reused. Needs ``penpath[ml]`` and network on the first run.

To regenerate ``EXPECTED`` after an intentional default-output change, run from
the repository root with vpype installed and paste the hashes it prints:

    uv run python scripts/smoke_test.py --print-hashes
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "images" / "reference"

DIR_NAME = "smoke dir ñ"
IMAGE_NAME = "foto ñ 写真.png"
SVG_NAME = "salida ñ 写真.svg"
GCODE_NAME = "salida ñ 写真.gcode"
PROJECT_NAME = "proyecto ñ 写真.yaml"
PROJECT_SVG_NAME = "proyecto ñ 写真.svg"

EXPECTED = {
    SVG_NAME: "081581eb0632ebed1207ece66eac88edcfbea8070a9031b4b4b8ff94d19ad936",
    PROJECT_SVG_NAME: "081581eb0632ebed1207ece66eac88edcfbea8070a9031b4b4b8ff94d19ad936",
    GCODE_NAME: "2b2b88546afe90bc85324d5efd04c1ff7b98b1c518479721b93d4dd820962f50",
}

PROJECT_YAML = f"""\
version: 1
image:
  path: "{IMAGE_NAME}"
  filters: {{}}
pfm: {{pfm_type: sketch_lines, settings: {{}}}}
pen: {{name: fine, width_mm: 0.3}}
paper: {{name: a4, width_mm: 210, height_mm: 297}}
output_path: "{PROJECT_SVG_NAME}"
"""

# A legacy Windows console: no UTF-8 mode, a code page without ✓ or 写真.
LEGACY_CONSOLE = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}

VPYPE_FALLBACK_MESSAGE = "vpype not found"


class SmokeError(RuntimeError):
    """A smoke step failed."""


def _vpype_names() -> tuple[str, ...]:
    return ("vpype.exe", "vpype") if os.name == "nt" else ("vpype",)


def isolated_path(penpath_exe: Path | None) -> str:
    """Return ``PATH`` without the penpath executable's folder or any vpype folder."""
    dropped = {penpath_exe.resolve().parent} if penpath_exe is not None else set()
    kept: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        folder = Path(entry)
        if any((folder / name).is_file() for name in _vpype_names()):
            continue
        if folder.exists() and folder.resolve() in dropped:
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


class Runner:
    """Run penpath commands with a fixed command prefix and environment."""

    def __init__(self, command: list[str], env: dict[str, str]) -> None:
        self.command = command
        self.env = env

    def run(self, *args: str | Path, cwd: Path | None = None) -> str:
        """Run one penpath command; return its combined output, raise on failure."""
        full = [*self.command, *(str(arg) for arg in args)]
        print("$", " ".join(full), flush=True)
        result = subprocess.run(
            full,
            cwd=cwd,
            env=self.env,
            capture_output=True,
            check=False,
        )
        # Decode leniently: the child writes in the legacy code page.
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        print(output, flush=True)
        if result.returncode != 0:
            raise SmokeError(f"exit code {result.returncode}: {' '.join(full)}")
        return output


def sha256(path: Path) -> str:
    """Return the SHA-256 of a file as hex."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_core(runner: Runner, work: Path) -> None:
    """Run --version, convert, convert --project and gcode in ``work``."""
    runner.run("--version")
    work.mkdir(parents=True, exist_ok=True)
    image = work / IMAGE_NAME
    shutil.copyfile(FIXTURES / "circle.png", image)

    svg = work / SVG_NAME
    output = runner.run(
        "convert", image, "-o", svg, "-s", "seed=42", "--max-resolution", "128", cwd=work
    )
    if VPYPE_FALLBACK_MESSAGE in output:
        raise SmokeError("convert did not find vpype")
    if not svg.is_file():
        raise SmokeError(f"convert wrote no {svg}")

    (work / PROJECT_NAME).write_text(PROJECT_YAML, encoding="utf-8")
    output = runner.run(
        "convert",
        image,
        "--project",
        work / PROJECT_NAME,
        "-s",
        "seed=42",
        "--max-resolution",
        "128",
        cwd=work,
    )
    if VPYPE_FALLBACK_MESSAGE in output:
        raise SmokeError("convert --project did not find vpype")

    runner.run("gcode", svg, "--profile", "generic", "-o", work / GCODE_NAME, cwd=work)


def check_hashes(work: Path, *, print_only: bool = False) -> None:
    """Compare the outputs in ``work`` with ``EXPECTED``."""
    failures = []
    for name, want in EXPECTED.items():
        path = work / name
        if not path.is_file():
            failures.append(f"{name}: missing")
            continue
        got = sha256(path)
        if print_only:
            print(f'    "{name}": "{got}",')
        elif got != want:
            failures.append(f"{name}: sha256 {got} != expected {want}")
    if failures:
        raise SmokeError("; ".join(failures))
    if not print_only:
        print("smoke output bytes match the Linux reference")


def run_ml(runner: Runner, work: Path) -> None:
    """Run every model-backed command once on the awkward paths."""
    face = work / "cara ñ 写真.jpg"
    shutil.copyfile(FIXTURES / "face.jpg", face)
    outputs = {
        "cutout": work / "recorte ñ.png",
        "cutout-point": work / "recorte punto ñ.png",
        "depth": work / "profundidad ñ.png",
        "erase": work / "borrado ñ.png",
        "upscale": work / "grande ñ.png",
        "depth-auto": work / "relieve ñ.svg",
    }
    runner.run("cutout", face, "-o", outputs["cutout"], cwd=work)
    runner.run("cutout", face, "--point", "400,400", "-o", outputs["cutout-point"], cwd=work)
    runner.run("depth", face, "-o", outputs["depth"], cwd=work)
    runner.run("erase", face, "--box", "300,600,500,800", "-o", outputs["erase"], cwd=work)
    runner.run("upscale", work / IMAGE_NAME, "-o", outputs["upscale"], cwd=work)
    runner.run(
        "convert",
        face,
        "-o",
        outputs["depth-auto"],
        "--max-resolution",
        "128",
        "-f",
        "depth_fade:depth=auto",
        cwd=work,
    )
    missing = [str(path) for path in outputs.values() if not path.is_file()]
    if missing:
        raise SmokeError(f"ml commands wrote no {missing}")
    # The models are cached now: a second run must not need the network.
    runner.run("cutout", face, "--no-download", "-o", work / "recorte 2 ñ.png", cwd=work)


def check_model_cache(python: str, env: dict[str, str], expected: Path) -> None:
    """Check penpath's cache folder is ``expected`` and holds the downloaded models."""
    result = subprocess.run(
        [python, "-c", "from penpath.core.paths import cache_dir; print(cache_dir())"],
        env={**env, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    actual = Path(result.stdout.strip())
    expected = expected.expanduser()
    print(f"penpath cache folder: {actual}")
    if actual.resolve() != expected.resolve():
        raise SmokeError(f"cache folder is {actual}, expected {expected}")
    models = sorted(path.name for path in actual.rglob("*.onnx"))
    print(f"cached models: {models}")
    if len(models) < 5:
        raise SmokeError(f"expected at least 5 cached .onnx models in {actual}, found {models}")


def build_runner(args: argparse.Namespace) -> Runner:
    """Return the runner for ``--penpath`` (or this interpreter's ``-m penpath``)."""
    env = dict(os.environ)
    env.update(LEGACY_CONSOLE)
    penpath_exe = Path(args.penpath).resolve() if args.penpath else None
    if args.isolated_path:
        env["PATH"] = isolated_path(penpath_exe)
        if shutil.which("vpype", path=env["PATH"]):
            raise SmokeError("vpype is still on the isolated PATH")
    command = [str(penpath_exe)] if penpath_exe else [sys.executable, "-m", "penpath"]
    return Runner(command, env)


def main(argv: list[str] | None = None) -> int:
    """Run the smoke test; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--penpath", help="penpath executable (default: python -m penpath)")
    parser.add_argument(
        "--python", help="interpreter for the `-m penpath --version` check (default: this one)"
    )
    parser.add_argument("--workdir", type=Path, help="folder for the outputs (default: temp)")
    parser.add_argument("--isolated-path", action="store_true", help="hide vpype from PATH")
    parser.add_argument("--ml", action="store_true", help="also run the model-backed commands")
    parser.add_argument(
        "--expect-cache",
        type=Path,
        help="with --ml: the folder penpath must cache the models in",
    )
    parser.add_argument("--print-hashes", action="store_true", help="print new EXPECTED values")
    args = parser.parse_args(argv)
    # This script's own console may be a legacy code page too.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    with tempfile.TemporaryDirectory(prefix="penpath-smoke-") as temp:
        work = (args.workdir or Path(temp)) / DIR_NAME
        try:
            runner = build_runner(args)
            python = args.python or sys.executable
            Runner([python, "-m", "penpath"], runner.env).run("--version")
            run_core(runner, work)
            check_hashes(work, print_only=args.print_hashes)
            if args.ml:
                run_ml(runner, work)
                if args.expect_cache:
                    check_model_cache(python, runner.env, args.expect_cache)
        except SmokeError as error:
            print(f"smoke test failed: {error}", file=sys.stderr)
            return 1
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
