# penpath Testing Guide

**Status**: Mandatory QA process
**Goal**: Prove the image → SVG → G-code path works, and keep it working

This guide says how to run the tests and lists every gate the suite enforces.
Per-task measurement histories were removed; the evidence lives in the task
threads and in git history. Measurement-only work (Patch Hatch, TSP, Squiggle) is not a gate and is deliberately absent from the table below.

## Test layout

- `tests/unit/` — fast, isolated checks of functions in `src/penpath`.
- `tests/integration/` — the full pipeline, the real CLI, file I/O and vpype.
- `tests/fixtures/images/` — reference photos and generated basic-shape fixtures.
- `tests/fixtures/golden/` — checked-in SVG and G-code outputs, compared byte for
  byte.
- `tests/fixtures/projects/` and `tests/fixtures/profiles/` — sample inputs.
- `tests/benchmarks/` — scripts run by path, not collected by pytest.
- `tests/pil_pixels.py` — `pixel_values(image)`, an image's pixels as a list on
  every supported Pillow version. Use it instead of `Image.getdata()`, which
  Pillow 14 removes.

`pyproject.toml` registers the `slow` marker and sets
`addopts = "-vs --strict-markers -m 'not slow'"`. A bare pytest run is fast;
an explicit `-m` replaces that default rather than adding to it. It also turns any
Pillow deprecation warning into an error (`filterwarnings`), so a call Pillow
will remove fails a test before the next Pillow major arrives. Install the
tools once with `uv sync --extra dev`. All commands below start at the repository root.

The reference images are `tests/fixtures/images/reference/circle.png`,
`gradient.png`, `sphere.png`, `face.jpg`, `photo.jpg` and `santa.jpg`. Basic
shapes are generated PBM files under `tests/fixtures/images/basic/`, with their
pixel counts pinned in `tests/integration/test_basic_shapes.py`.

## How gates are measured

Likeness gates render the shipped defaults through the same image → SVG →
strokes → simulator path a user gets from `penpath convert` and `penpath
evaluate`, then compare the simulated plot with the source image. They assert
SSIM and coverage, bbox area, ink spread and tone measures; a blank page and a
random scribble must fail. Cost gates read the same strokes and bound pen-up
travel, pen lifts, stroke counts and tiny segments. Every gate fixes the seed
(42) and uses the shipped settings: a floor is never met by special test-only
settings. Golden tests compare output bytes, and CLI tests assert exit codes
rather than parsing human-readable output.

## What runs when

| Check | On a pull request | After the merge (push to `main`) | Nightly |
|---|---|---|---|
| Lint, types, unit, integration, build (the required checks) | yes, always | yes | full suite, slow gates included, on Ubuntu |
| Python 3.11 and 3.12 | yes | yes | |
| GUI tests | Ubuntu, Windows | + macOS | the GUI on the real window systems of Windows and macOS |
| Unit and integration tests on other systems | Windows | + macOS, Linux ARM, Windows on ARM | |
| Installed wheel | Ubuntu, Windows | + macOS, Linux ARM, Windows on ARM | |
| Slow quality gates, ML models, Intel Mac | | yes | |
| Visual diff | changes to `src/` or the dependencies | | |

- **Why macOS and ARM are off pull requests** (#430): macOS jobs waited 30 to 50
  minutes for a machine, and pull requests merged without them anyway. ARM
  repeats the same suite on the same operating systems.
- **A failure after the merge opens an issue**, "CI fails on main", with links to
  the failed jobs (`main-failure` job). While that issue is open, later failures
  are added to it as comments. Close it when `main` is green.
- **Documentation-only pull requests** (`docs/`, `skills/`, the root's `*.md`) run
  just the required checks, which include the documented commands.
- **A new push cancels the pull request's old run**. Runs on `main` always finish.
- To run everything on a branch: Actions > CI > Run workflow.

## Run the tests

### Fast run (default)

```bash
uv run pytest
```

Runs only fast tests: this is what a pull request runs. Add `-n auto` to use
every core, as CI does (pytest-xdist, in the `dev` extra); `-n 2` if memory is
short, since each GUI test also starts its own drawing processes. Tests must not
share files: use `tmp_path`, never a fixed path.

### Unit tests only

```bash
uv run pytest tests/unit -q
```

CI runs the same selection with a coverage floor:

```bash
uv run pytest tests/unit -v -n auto -m 'not slow' --cov=penpath --cov-fail-under=75 --cov-report=term-missing
```

### Integration tests

```bash
uv run pytest tests/integration -q
```

CI runs the fast ones in parallel:

```bash
uv run pytest tests/integration -v -n auto -m 'not slow' --ignore=tests/integration/test_sketch_lines_gate.py
```

### Slow quality gates

```bash
uv run pytest -m slow
uv run pytest -m 'slow or not slow'
```

The first runs only the render-and-assert quality gates; the second runs
everything, as CI on `main` and the nightly runner do. A single gate can also be
run by path, for example `uv run pytest tests/integration/test_hatch_gate.py -s`.
The `slow` marker is reserved for tests that render reference images and assert
likeness, readability or plot-cost floors.

### Nightly workload

```bash
bash scripts/nightly.sh
```

`tests/unit/test_ci_config.py` asserts this exact command appears in README.md
and in this file. The script syncs the `dev` and `vpype` extras, times one
`penpath convert` of `tests/fixtures/images/reference/photo.jpg` with seed 42,
then runs `uv run pytest tests/unit tests/integration -vs -m 'slow or not slow'`.
It stops at the first failed command. On a host without GNU time, use
`PENPATH_NIGHTLY_TIME=gtime bash scripts/nightly.sh`.

### GUI and CLI give the same drawing

`tests/gui/test_cli_parity.py` checks that the desktop app and `penpath convert`
make the same files for the same steps. Each scenario lists its steps once; a
step says what a person does in the window (choose a style, type a setting,
add a filter, choose a palette, Apply, Undo) and which `convert` options ask
for the same thing. The test drives the real Inspector widgets and the Export
dialog, runs `penpath convert` and `penpath gcode` in a subprocess with the
options written in the scenario (never the GUI's own command), and requires
byte-identical SVG and G-code. It also runs the `penpath convert --project`
command the Export dialog shows and requires the same SVG.

On a mismatch the message gives the stroke count per pen layer on both sides
and the first differing SVG elements or G-code lines; both sides' files stay in
pytest's temporary folder.

The test compares vpype-optimised files, so it needs the `vpype` extra: it
skips without vpype locally and fails in CI (`CI` set), whose GUI job installs
the extra. Add a scenario when the GUI gains a control that changes the
drawing: a step helper (`style`, `setting`, `page`, `margin`, `filter_step`,
`palette`, `apply`, `undo`) or a new one beside them. Keep pages small
(`SMALL` = 100 x 100 mm) and end with one Apply so each scenario stays at a
few seconds per drawing.

### G-code safety and property-based tests

`tests/gcode_safety.py` replays G-code like a machine (its own small reader,
apart from the writer and the preview) and reports moves outside the
machine's travel, the pen below `z_down`, `M25` on Marlin profiles, inches or
arcs, ink off the page, ink that is not exactly the drawing (missing, extra,
overshooting or doubled strokes and dots), a pause with the pen on the paper,
a pen change without a pause, a frame that is not the frame asked for, and
the pen left down at the end. `tests/unit/test_gcode_safety.py` breaks good
G-code on purpose and checks each problem is found.

It is used by:

- `tests/integration/test_gcode_safety.py`: real drawings (stipple, hatch,
  flow_hatch, tsp, a palette) through `penpath gcode` for every built-in
  profile, with and without a frame, and the golden G-code;
- `tests/unit/core/output/test_gcode_properties.py` (hypothesis): random
  drawings with dots, repeated points and strokes shorter than a ramp, on
  random pages placed anywhere on every profile's bed;
- `tests/integration/test_pfm_properties.py` (hypothesis): every PFM on random
  pictures (grey, colour, transparent; flat, noise, gradient, checker, white,
  black) and pages: no error, strokes inside the margins, the same SVG for the
  same seed, and safe G-code for the Aquila.

Hypothesis settings live in `tests/conftest.py`. The default `ci` profile runs
a fixed set of examples (`derandomize=True`), so a PR never fails by chance;
`scripts/nightly.sh` sets `HYPOTHESIS_PROFILE=nightly` (150 random examples
per test). A failure prints the smallest example found and a
`@reproduce_failure(...)` line: add it above the test to replay it, fix the
bug, then keep the case as a plain test (as
`test_every_style_copes_with_a_one_pixel_wide_picture` does).

### Visual diff on pull requests

Golden files say *that* a drawing changed; someone still has to look at it to
say whether the change is good. The `Visual diff` workflow
(`.github/workflows/visual-diff.yml`, #396) runs `scripts/visual_diff.py` on
every pull request that touches `src/`, the dependencies or the script:

1. `cases` lists the drawings: every PFM and every PFM preset on three
   free-licence photos (`face.jpg`, `photo.jpg`, `cathedral.jpg`), plus
   `hatch`, `flow_hatch` and `sketch_lines` with the `stabilo_88` palette on
   `sunflower.jpg`. A6 page, seed 1, no vpype: 75 drawings.
2. `render` draws them all twice: with the PR's base and with the PR (its merge
   commit), each with its own install. The step needs only the standard
   library, so the PR's copy of the script drives the base's `python -m
   penpath convert`.
3. `compare` (PR's environment) renders both SVGs at 4 px/mm and puts each pair
   in one of: `identical` (same bytes), `minor` (bytes differ, nothing to look
   at), `changed`, `new`, `broken` (draws on main, fails on the PR),
   `removed`, `failed` (fails on both).

A drawing is `changed` when either:

- the **tone difference** is above 2 %: the mean difference of the two
  renders blurred to 3 mm (what the eye sees from a step back, so moved hatch
  lines or dots don't count but a lighter face does; colour drawings per
  channel); or
- a **plot number** moved past its tolerance: ink length, inked share of the
  page and plot time (`aquila` profile) 4 %, pen lifts and strokes 20 %.

The limits come from two runs of all 75 drawings. Changing only the seed
(other random lines, same look) gave tone differences up to 1.6 % and lift or
stroke counts off by up to 12 %; it flags 2 drawings, both through their
numbers. A real tone change (`--max-coverage 0.8` -> `0.7`) flags 27 of 33
changed drawings; the other 6 (spiral, regions, triangles) hardly changed.

The workflow posts one PR comment (updated on each push) with a table of the
flagged drawings, before -> after for each number. The job summary carries the
same report, for PRs whose token can't comment (forks, Dependabot). It uploads
the `visual-diff` artifact: `report.md`, `report.json` and
`sheets/changed_N.png`, with main | PR | difference rows for the changed and
new drawings only. It also lists drawings that got much slower to draw
(1.5x and 3 s); that never fails the check.

The check fails when a drawing is `changed`, `broken` or `removed`. If the
change is intended, look at the sheet and add the `visual-change` label: the
workflow runs again, still posts the report, and passes. The check is not one
of the required ones.

Run it locally, with a checkout of main in `../main` (its own `.venv`):

```bash
uv run python scripts/visual_diff.py cases -o /tmp/vd/cases.json
../main/.venv/bin/python scripts/visual_diff.py render /tmp/vd/cases.json /tmp/vd/base
uv run python scripts/visual_diff.py render /tmp/vd/cases.json /tmp/vd/head
uv run python scripts/visual_diff.py compare /tmp/vd/base /tmp/vd/head -o /tmp/vd/report
```

Each `render` takes about 4-5 minutes on 4 cores, `compare` about 2-3.
`tests/integration/test_visual_diff_script.py` checks the steps on small
hand-made drawings.

### GUI screens on pull requests

The same workflow's `gui-screens` job (#398) runs the GUI walkthrough below
(`scripts/gui_native_check.py`) offscreen on Linux, on the PR's base and on
the PR, each side with its own copy of the script and its own install.
`--stable-temp` puts the walkthrough's files in a fixed temporary folder, so
paths shown in dialogs are the same on both sides. Two runs of the same code
then give identical screenshots, apart from about 16 pixels of a busy
indicator in the style gallery.

`scripts/gui_screens_diff.py` pairs the screenshots by name (the step number
is dropped, so a new step doesn't shift every name). A screen counts as
changed when more than 50 pixels and 0.02 % of its pixels differ by more than
24/255 in a channel, or its size changed. The report (changed, new and
missing screens, and any walkthrough step that failed) is the second part of
the PR comment and the job summary. The `gui-screens` artifact holds
main | PR | difference sheets (changed pixels in red over the PR's screen)
and the PR's whole walkthrough (report and screenshots).

Changed screens never fail the check: look at the sheet. A walkthrough step
that fails on the PR does fail it (a failure on main too is only reported).

Run it locally from a checkout of main in `../main`:

```bash
(cd ../main && QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/gui_native_check.py --stable-temp --out /tmp/gui-base)
QT_QPA_PLATFORM=offscreen uv run python scripts/gui_native_check.py --stable-temp --out /tmp/gui-head
uv run python scripts/gui_screens_diff.py /tmp/gui-base /tmp/gui-head -o /tmp/gui-report
```

### GUI journeys

`tests/gui/test_journeys.py` chains the window's actions the way a person
does, and checks the files at the end:

- open a photo, choose a style, try two seeds as variations, compare them,
  export, Save as, close, reopen the session and export again: the same SVG
  and G-code (from the session's cache);
- add two steps, undo and redo through them, disable the first: the replayed
  step exports the same SVG and G-code as drawing that style straight on the
  photo;
- the exported G-code passes the safety replay (`tests/gcode_safety.py`).

### Native GUI check (Windows and macOS, nightly)

CI's GUI tests run offscreen. The nightly workflow's `gui-native` job also runs
the GUI on the real window system of `windows-latest` and `macos-latest`, at
screen scale 1 and 2 (`QT_SCALE_FACTOR`), with:

```bash
uv run python scripts/gui_native_check.py --out gui-check
```

The script works through the GUI like a person would:

1. Open a photo from a path with spaces and non-ASCII characters.
2. Crop it, then save the session into a non-ASCII folder.
3. Draw `flow_hatch` in a `spawn` worker, then a two-style variant group.
4. Open the variations dialog, the suggestions, the style gallery and the compare view.
5. Export SVG, G-code and the project file.
6. Open the cut-out and erase editors, the parts window and a native file dialog.
7. Switch to the dark theme.
8. Close the session and reopen it from the cache.

Each step is timed. Every window is screenshotted (native dialogs as a
whole-screen grab). Any message box that pops up is recorded and closed, so a
run never hangs. The job uploads `report.md`, `report.json` and the screenshots
as the artifact `gui-check-<os>-scale-<n>`, and puts the report in the job
summary. It fails if a step fails or a message box appears.

### The GUI from an installed wheel

CI's `installed-wheel` job builds the wheel, installs it with
`pip install "penpath-*.whl[gui]"` into a clean, unactivated venv on
Linux and Windows (x86-64 and ARM) and macOS, and runs the same walkthrough offscreen from that
venv:

```bash
QT_QPA_PLATFORM=offscreen "$venv/bin/python" scripts/gui_native_check.py --installed --out gui-check
```

`--installed` adds a first step that fails if penpath is imported from the
checkout's `src/` instead of the wheel, or if the wheel's bundled fonts (Inter,
Hanken Grotesk) or window icon don't load. So a GUI file missing from the
wheel, or a `gui` extra that doesn't install, fails the PR. The report goes in
the job summary; the screenshots are uploaded as `installed-wheel-gui-<os>`
when the job fails.

Look through the screenshots after GUI changes. They show what the steps
can't check: clipped text, the wrong font (`fonts_bundled` in the report),
and scaling. The runners' screens are 1024 x 768, so at scale 2 the window is
squeezed onto a 512 x 384 logical screen. That run checks sharp text and icons
at 2x, not the layout of a real high-DPI screen.

To run it by hand: Actions > Nightly > Run workflow. Run it locally on any
desktop; with `QT_QPA_PLATFORM=offscreen` it also runs without a display.

### Mutation testing (nightly)

Agents write most of penpath's tests, so some may pass whatever the code does.
The nightly workflow's `mutation` job runs [mutmut](https://github.com/boxed/mutmut)
on the `src/penpath` modules a commit touched in the last 24 hours (the GUI
is left out: the job has no Qt):

```bash
uv pip install "mutmut>=3.10,<4"
uv run python scripts/mutation_nightly.py --since "24 hours ago" --budget 120 --out mutation-report
```

mutmut changes the code one small edit at a time (`<` to `<=`, `+` to `-`, a
constant to another, ...) and runs the unit tests that reach the changed
function. A mutant the tests still pass on ("survived") is code that runs but
that no test checks. The settings are in `[tool.mutmut]` in `pyproject.toml`;
the script adds `only_mutate` for the run and puts the file back afterwards.
mutmut first runs the whole unit suite twice (a clean run, then one that
records which tests reach which function), so even one changed module takes
about 17 minutes locally (`core/cancel.py`: 20 mutants, 16 killed, 4 survived).

`--budget` (minutes) stops `mutmut run`; the mutants it finished are still
reported and the rest are marked `not checked`. The job writes
`mutation-report/REPORT.md` (counts per module, then each surviving mutant's
diff) into the job summary and uploads it with `results.json` as the
`mutation-report` artifact. It is report-only: survivors don't fail it; mutmut
failing to run does (for example a unit test failing on the unchanged code).

On GitHub mutmut runs in a capped cgroup (`systemd-run --scope`, 12 GB, no
swap, 4000 tasks). Some mutants turn a loop into an endless one that fills
memory in seconds (`JobQueue.poll` appending forever); without the cap the
first nightly runs lost the whole runner. With `OOMPolicy=continue` the kernel
kills only that mutant, and mutmut reports it as `segfault` (the "Other"
column). Treat it as killed: the tests did notice.

For a survivor, add or tighten a test so it fails, or mark the line
`# pragma: no mutate` when the change cannot matter. To try one module by hand:

```bash
uv run python scripts/mutation_nightly.py --files src/penpath/core/cancel.py --budget 60
uv run mutmut show penpath.core.cancel.x_check__mutmut_1   # one mutant's diff
```

To run the nightly job by hand: Actions > Nightly > Run workflow.

### Coverage, types and lint

```bash
uv run pytest --cov=penpath --cov-report=term-missing
uv run mypy --strict src
uv run ruff check src tests
uv run ruff format --check src tests
```

Coverage is measured in three CI jobs and combined into one report (#399):

| Job | Tests | Data file |
|---|---|---|
| `Unit Tests` | `tests/unit` | `unit.coverage` |
| `Integration Tests` | `tests/integration` (not slow) | `integration.coverage` |
| `GUI (ubuntu-latest)` | `tests/gui`, `tests/unit/test_gui_extra.py` | `gui.coverage` |

`[tool.coverage.run]` uses `patch = ["subprocess"]`, so the job queue's
`spawn` workers and CLI subprocesses are measured too, and `relative_files`,
so the files combine. `Unit Tests` keeps its floor, 75 % of the non-GUI code
(`coverage report --omit='*/penpath/gui/*' --fail-under=75`). The
`Coverage Report` job downloads the three files and runs

```bash
uv run python scripts/coverage_combine.py coverage-data --summary "$GITHUB_STEP_SUMMARY"
```

which writes each suite's total and the combined total (whole package and
without `penpath.gui`) and a per-file table to the job summary, `coverage.xml`
for Codecov and `htmlcov/` (the `coverage-html` artifact). A line any suite
runs counts as covered. A suite whose job failed is listed as "no data". The
report job does not block a pull request. The blocking CI jobs are
`Lint & Format`, `Type Check (mypy)`, `Unit Tests`, `Integration Tests` and
`Build Wheel`, plus the `Quality Gates (Slow)` job on `main`.

## Enforced gates

One row per gate the suite actually enforces. Thresholds are copied from the
test constants; fixtures and bounds come from the same modules. Withdrawn
targets and measured values are not gates and are not listed. In the last
column, paths are arguments to `uv run pytest` from the repository root;
`(slow)` means the test needs `-m slow` or its explicit path to be selected.

| Gate | Fixtures / scope | Enforced thresholds | Command or marker |
|------|------------------|---------------------|-------------------|
| Sketch Lines likeness (LUC-47) | `circle.png`, `gradient.png`, `sphere.png`, `face.jpg`, `photo.jpg`; A4 210x297 mm, margin 10 mm, 0.3 mm pen, seed 42, 4x4 grid; blank and random baselines | SSIM floors: circle 0.53, gradient 0.47, sphere 0.79, face 0.57, photo 0.18; covered width/height 0.60; bbox area 0.40; ink per 4x4 cell 0.0003; tone ratio 2.0; white ink < 0.01; dark-decile ink < 0.85; rank >= 0.75 (blank and random < 0.75); dark-tile ink 0.20–0.92; dark tiles >= 8 | `tests/integration/test_sketch_lines_gate.py -s` (slow) |
| Sketch Lines photo readability (LUC-128) | `face.jpg`, `photo.jpg`; medium pen, 180x180 mm, 10 px/mm preview | dark textured tiles >= 8; rank >= 0.75; max dark-tile ink 0.20–0.92 | `tests/integration/test_sketch_lines_readability.py -s` (slow) |
| Basic shapes (LUC-75/78) | Six 64x64 PBM fixtures rendered at 400x400, seed 42, A4 / 0.3 mm; blank and random baselines | Fields per shape: likeness min / ink-outside max / dark-coverage min / tone-ratio min / drawing length mm max / strokes max / lifts max. `black_square` 0.82/0.10/0.35/2.0/23000/80/80; `white_square` 0.14/0.12/0.36/1.05/135000/440/440; `black_disc` 0.57/0.10/0.36/2.0/60000/200/200; `horizontal_line` 0.96/0.25/0.30/2.0/3000/12/12; `checkerboard` 0.49/0.20/0.36/2.0/78000/300/300; `triangle` 0.54/0.10/0.36/2.0/67000/220/220; strokes >= 1 | `tests/integration/test_basic_shapes.py -s` (slow subset) |
| Max fill calibration (LUC-89) | `dark_figure`, `light_figure`, `gradient`, 400x400; sweep 60/70/80/90/100; seed 42; `--no-auto-equalize` | default `max_fill` 80; capped ink < 0.9 x full; capped dark ink > 0.05; capped SSIM > full SSIM - 0.03; the three tone bands strictly descend; CLI `max_fill=0` and `max_fill=101` exit 2 | `tests/integration/test_max_fill.py -s` (slow subset) |
| Multi-pen per-layer (LUC-50/123) | `photo.jpg`, `stabilo_88` palette, A4 margin 10 mm, `--background-method global --no-key-layer`, seed 42, 4x4 grid; union and per-pen regions | Union: SSIM 0.18, width 0.60, height 0.60, bbox 0.40, ink/cell 0.0003, tone ratio 2.0. Region defaults: recall 0.30, precision 0.50, extent width/height 0.60, bbox 0.40, cell recall 0.75. Overrides: `light_blue` precision 0.05; `brown` height 0.30/bbox 0.30/cell 0.40; `black` recall 0.55/precision 0.60; `blue` precision 0.10; `light_green` height 0.45/cell 0.50; `purple` height 0.12/bbox 0.10/cell 0.30. Sparse-layer pins `abs=0.02` | `tests/integration/test_multi_pen_gate.py -s` (slow subset) |
| Contour (LUC-146) | `face.jpg`, `photo.jpg`, `santa.jpg`; `contour_portrait`, `contour_silhouette`; A4, 0.3 mm pen, DPI 96, max resolution 512, 2 px edge tolerance, 0.5 mm tiny segment | edge alignment >= 0.60; coverage width/height >= 0.60; area >= 0.40; strokes <= 450 (was 250 before the 0.3.0 rebuild, which draws eyes, mouths and suit details as separate strokes; measured 79 - 371); length <= 28000 mm (measured 1.7 - 5.2 m); tiny segments <= 10 and <= 0.05 fraction (measured 0); santa preview 1188x840 with ink | `tests/integration/test_contour_gate.py -s` (slow) |
| Sketch Squares (LUC-149) | `face.jpg`, `photo.jpg`, `santa.jpg`; preset `crosshatch-grid` (`coarse` and `fine` too until 0.2.0); A4, 0.3 mm pen, DPI 96, max resolution 384, 3 px dark tolerance; blank and random baselines | dark recall >= 0.19; ink precision >= 0.67; coverage width/height/area >= 0.94; strokes <= 600; length <= 170000 mm; tiny segments <= 25 and <= 0.01 fraction | `tests/integration/test_sketch_squares_gate.py -s` (slow) |
| Stipple (LUC-154) | `circle.png`, `gradient.png`, `sphere.png`, `face.jpg`, `photo.jpg`, `santa.jpg`; `stipple` defaults (`stipple_fine` measured too), 190x190 mm margin 10 mm, 0.4 mm pen, seed 42, 4x4 grid; blank, random and ideal baselines | width/height >= 0.70; bbox area >= 0.51; ink/cell >= 0.0004; tone ratio >= 8.0; length <= 20000 mm; travel <= 14000 mm; lifts <= 10000; tiny segments 0 and 0 fraction; strokes <= `max_strokes`; two-pen midpoint share >= 0.90 | `tests/integration/test_stipple_gate.py -s` (slow) |
| Spiral Sawtooth (LUC-138/203) | `face.jpg`, `photo.jpg`, `santa.jpg`; the defaults (the old `:fine` values since 0.2.0, when the presets went); shapes `circle`, `ellipse`, `cover`; 190x190 mm, margin 0, 0.4 mm pen, seed 42 | width >= 0.85; height >= 0.80; bbox >= 0.70; ink/cell >= 0.0025; tone ratio >= 0.60; dark textured ink >= 0.65; lifts <= 3; length <= 100000 mm; tiny segments 0 and 0 fraction; raw and final strokes 1 and lifts 0 | `tests/integration/test_spiral_gate.py -s` (slow) |
| Hatch (LUC-167) | `face.jpg`, `photo.jpg`, `gradient.png`, `sphere.png`; the defaults (the old `hatch:crosshatch`; `hatch:default` until 0.2.0); A5 margin 10 mm, 0.4 mm pen, seed 42; blank, random and ideal baselines | face: SSIM 0.48, width/height/area 0.94, ink spread 0.017, tone ratio 5.0, rank 0.75, dark-textured ink max 0.75. photo: SSIM 0.54, width/height/area 0.94, ink spread 0.017, tone ratio 1.5, rank 0.86, dark-textured ink max 0.75. 8 gradient strips spread > 0.01 with ends >= 0.5 apart; spacing >= PEN_WIDTH_MM (0.4) - SPACING_TOLERANCE_MM (0.01); photo lifts x 5 <= Sketch Lines lifts; working width 525 px; wall time < 30 s; seeded SVG byte-identical | `tests/integration/test_hatch_gate.py -s` (slow) |
| Flow Hatch | `face.jpg`, `photo.jpg`, `gradient.png`, `sphere.png`; the defaults; A5 margin 10 mm, 0.4 mm pen, seed 42, `--max-coverage 1`; blank, random and ideal baselines (hatch gate harness) | face: SSIM 0.48, width/height/area 0.94, ink spread 0.012, tone ratio 5.0, rank 0.90. photo: SSIM 0.36, width/height/area 0.94, ink spread 0.014, tone ratio 2.5, rank 0.90. sphere: SSIM 0.75, rank 0.85. Rank above blank and random; no geometry failures; dark-textured ink <= 0.92 (uncapped; the default cap is 0.8); lifts face <= 2800, photo <= 1400; length face <= 45000 mm, photo <= 24000 mm; tiny segments <= 0.12 x strokes; wall time < 45 s; 8 gradient strips non-increasing (0.01 tolerance) with ends >= 0.5 apart; seeded SVG byte-identical | `tests/integration/test_flow_hatch_gate.py -s` (slow) |
| Wavefront | `face.jpg`, `photo.jpg`, `gradient.png`, `sphere.png` (repeatability only); the defaults; A5 margin 10 mm, 0.4 mm pen, seed 42, `--max-coverage 1`; blank, random and ideal baselines (hatch gate harness) | face: SSIM 0.40, area 0.94, ink spread 0.030, tone ratio 2.4, rank 0.83. photo: SSIM 0.42, area 0.94, ink spread 0.033, tone ratio 1.9, rank 0.85. Rank above blank and random; no geometry failures; dark-textured ink <= 0.92; lifts face <= 280, photo <= 170; length face <= 29000 mm, photo <= 14000 mm; wall time < 45 s; 8 gradient strips non-increasing (0.01 tolerance) with a 0.45 spread; same SVG twice | `tests/integration/test_wavefront_gate.py` (slow) |
| Vignette (#280) | cathedral photo (`docs/images/sources/cathedral.jpg`) and `face.jpg`; hatch; with and without `-f vignette:mode=bottom,strength=0.85,inner=0.35,outer=0.9` (cathedral) and `-f vignette:mode=edges,strength=0.85,inner=0.35,outer=0.9` (face); A5 margin 10 mm, 0.4 mm pen, seed 42, `--max-coverage 1`; ink measured on the simulated plot in the top/bottom fifth (cathedral) and centre/corner (face) | cathedral bottom ink drops at least 75 % (measured 97 %), face corner ink drops at least 75 % (measured 82 %); kept zone (cathedral top, face centre) ink changes at most 15 % (measured 0.2 %) | `tests/integration/test_vignette_gate.py` (slow) |
| Depth fade | `face.jpg` + `face_depth.png`; hatch, flow_hatch, sketch_lines; with and without `-f depth_fade:depth=face_depth.png,strength=0.6`; A5 margin 10 mm, 0.4 mm pen, seed 42, `--max-coverage 1`; ink measured on the simulated plot inside the filter's own subject mask (> 0.9) and background (< 0.1) | background ink drops at least hatch 30 %, flow_hatch 58 %, sketch_lines 80 % (measured 34 / 64 / 89 %); subject ink changes at most 15 % (measured 0.3 - 9.7 %) | `tests/integration/test_depth_fade_gate.py` (slow) |
| Compare contact sheet (LUC-141) | Synthetic 64x64 dark/light image; `penpath compare --dpi=2 --max-resolution=64 --columns=3` | size `(398, 16 + rows*146 + (rows-1)*8)` with `rows = ceil(entries/3)`; PNG/RGB; stdout empty; stderr carries output path, ` px, ` and `N entries`; nonpositive options exit 2; bad image exit 1; a failed entry still writes the sheet | `tests/integration/test_compare_cli.py` (fast) |
| Performance and render budgets | 4080x3072 benchmark on 190x190 mm / 0.4 mm; 1200x900 CLI test; A5 148x210 mm at 3 and 50 px/mm | benchmark budget 30 s (exit 1 over); CI convert bound 120 s; `MAX_RENDER_MEGAPIXELS` 40.0; A5 at 3 px/mm gives (444, 630); 50 px/mm gives (7400, 10500) and is refused before allocation | `tests/benchmarks/benchmark_convert.py` (by path); `tests/integration/test_performance.py`, `tests/integration/test_render_budget.py` (fast) |
| Golden files | Checked-in SVG for `convert` and background masking; G-code for `generic`, `multi_pen`, `ramped` and `aquila` profiles | produced bytes equal golden bytes; regenerate only with `--update-golden` or `PENPATH_UPDATE_GOLDEN=1` | `tests/integration/test_convert_core_golden.py`, `test_background_masking.py`, `test_gcode_golden.py`, `test_gcode_cli.py` (fast) |
| CLI exit codes | CLI and API commands across the unit and integration suites | 0 success; 1 runtime error; 2 usage error; 3 validation error | unit CLI tests plus `tests/integration/test_gcode_cli.py`, `test_preview_evaluate.py`, `test_compare_cli.py` (fast) |

Older per-task gate links still resolve to this table:

<a id="sketch-lines-likeness-gate-luc-47"></a>
<a id="sketch-squares-readability-and-plot-cost-gate-luc-149-2026-11-27"></a>
<a id="contour-readability-and-plot-cost-gate-luc-146-2026-11-27"></a>
<a id="stipple-likeness-and-plot-cost-gate-luc-154-2026-11-27"></a>
<a id="hatch-acceptance-gate-luc-167-2026-11-27"></a>
<a id="contact-sheet-readability-luc-141-2026-11-27"></a>
</content>
