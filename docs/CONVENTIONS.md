# penpath Conventions

**Status**: Mandatory for all contributors  
**Enforced by**: CI (ruff, vulture, mypy, pytest)

---

## Language & Tooling

| Item | Version / Tool | Notes |
|------|----------------|-------|
| Python | ≥3.11 | `tomllib`, `zoneinfo`, `dataclasses`, `typing.Self`; no 3.12+ syntax (`type X = ...`, PEP 695 generics, unparenthesised `except A, B`): use `X: TypeAlias = ...` |
| Package Manager | `uv` (preferred) or `pip` | `uv sync` for reproducible installs |
| Build Backend | `hatchling` | `pyproject.toml` only, no `setup.py` |
| Formatter | `ruff format` | 100-char line length |
| Linter | `ruff check` | Rule families in `pyproject.toml`, including numpy-style docstrings (`D`) for `src`, complexity (`C90`, max 15), unused arguments, blind `except`, commented-out code and pytest style |
| Dead Code Detector | `vulture` | Min confidence 60 on `src/penpath`; only framework/API false positives whitelisted |
| Type Checker | `mypy --strict` | No `ignore_errors`, no `Any` without comment |
| Test Runner | `pytest` | Bare `pytest` runs the fast suite (`-m 'not slow'`); `pytest -m slow` runs the quality gates |
| Duplicate code | `pylint` (duplicate-code only) | Fails on a copied block of 15+ lines in `src` |
| Pre-commit | `pre-commit` | `.pre-commit-config.yaml`: `ruff format`, `ruff check`, `mypy`, `vulture` (tests run in CI) |
| Package check | `twine check --strict` | Built wheel and sdist metadata render on PyPI |

**CI Matrix**: Ubuntu latest. Lint, mypy, unit, integration and build run on Python 3.13, the newest supported (`requires-python = ">=3.11,<3.14"` until vpype supports 3.14, #413); the `Older Python` jobs run the unit tests on 3.11 and 3.12, and mypy and the integration tests on 3.11 (the floor). The unit and integration tests (plus `scripts/smoke_test.py`: convert/gcode on a path with spaces and non-ASCII letters, bytes checked against the Linux reference) also run on `windows-latest`, `macos-latest` (Apple silicon), `ubuntu-24.04-arm` and `windows-11-arm` on Python 3.13. `Installed wheel` (the same runners and `ubuntu-latest`, Python 3.13) pip installs the built wheel into a clean venv and runs it unactivated; `ML models` (the same runners as `Installed wheel`, main pushes and manual runs) runs every onnxruntime command with the models cached in the platform cache folder. `Intel Mac` (`macos-15-intel`, main pushes and manual runs) runs the tests, the smoke test, the models and the GUI walkthrough in one job; it installs with pip, because uv's lock file has an onnxruntime without Intel wheels. To regenerate the smoke hashes after an intentional output change: `uv run python scripts/smoke_test.py --print-hashes`. Lint, mypy, slow gates, nightly and build stay on Linux. mypy has no `python_version`: numpy ships different stubs per Python version, so it checks against the interpreter it runs on.

---

## Project Structure

```
penpath/
├── pyproject.toml          # Single source of truth
├── src/
│   └── penpath/            # Importable package
│       ├── __init__.py     # `__version__` from `importlib.metadata`
│       ├── __main__.py     # `python -m penpath`
│       ├── cli/            # Typer app only
│       ├── core/           # Pure logic, no CLI deps
│       └── presets/        # Built-in defaults
├── tests/
│   ├── unit/               # Fast, isolated, no external deps
│   ├── integration/        # Full pipeline, vpype, file I/O
│   └── fixtures/           # Golden files, test images
├── docs/
│   ├── FEATURES.md
│   ├── PLAN.md
│   ├── CONVENTIONS.md
│   ├── TESTING.md
│   └── CLI.md
└── .github/workflows/      # CI/CD
```

**Import Rule**: `from penpath.core import ...` — never relative imports across `core/`/`cli/` boundary.

---

## Code Style

### Formatting (ruff)
- Line length: 100
- Target version: py311 (the `requires-python` floor)
- Quote style: double
- Indent: 4 spaces
- Trailing commas: always (where valid)

### Naming
| Kind | Convention | Example |
|------|------------|---------|
| Modules | `snake_case` | `pfm_sketch_lines.py` |
| Classes | `PascalCase` | `SketchLinesPFM` |
| Functions | `snake_case` | `simplify_lines` |
| Constants | `UPPER_SNAKE` | `DEFAULT_PAPER_DPI` |
| Type vars | `PascalCase` + `_T` | `LineString_T` |
| Private | `_leading_underscore` | `_internal_helper` |

### Type Hints
- **All** public functions: full annotations (args + return)
- Use `from __future__ import annotations` (PEP 563)
- Prefer `list[T]`, `dict[K, V]`, `tuple[T, ...]` (Python 3.9+)
- Use `TypedDict` for JSON/YAML shapes
- No `Any` without `# type: ignore[reason]` comment
- `Self` for fluent builders, `Type[T]` for class factories

### Docstrings
- **Required**: Public classes, public methods, CLI commands
- **Style**: NumPy (multi-line) or one-liner for simple functions
- **Not required**: Private helpers, obvious getters/setters, test functions

```python
def simplify_lines(lines: list[LineString], tolerance_mm: float, dpi: int) -> list[LineString]:
    """Simplify lines using Ramer-Douglas-Peucker algorithm.

    Parameters
    ----------
    lines : list[LineString]
        Input geometries in image coordinates (pixels).
    tolerance_mm : float
        Maximum deviation in millimetres.
    dpi : int
        Image DPI for mm→pixel conversion.

    Returns
    -------
    list[LineString]
        Simplified lines, same coordinate system.
    """
```

---

## Testing Conventions

### Test Organization
```
tests/
├── unit/
│   ├── core/
│   │   ├── image/
│   │   │   ├── test_load.py
│   │   │   ├── test_filters.py
│   │   │   └── test_pipeline.py
│   │   ├── drawing/
│   │   │   └── test_pfm_sketch_lines.py
│   │   ├── geometry/
│   │   │   ├── test_simplify.py
│   │   │   ├── test_merge.py
│   │   │   └── test_sort.py
│   │   ├── output/
│   │   │   ├── test_vpype.py
│   │   │   └── test_svg.py
│   │   └── test_project.py
│   └── cli/
│       ├── test_config.py
│       └── test_convert.py
├── integration/
│   ├── test_full_pipeline.py
│   └── test_project_roundtrip.py
└── fixtures/
    ├── images/           # Small test images (<100KB each)
    ├── golden/           # Expected SVG outputs (checked in)
    └── projects/         # Sample project.yaml files
```

### Fast default and the slow marker

`pyproject.toml` registers `slow` and sets
`addopts = "-vs --strict-markers -m 'not slow'"`, so a bare `uv run pytest`
runs only the fast suite. Mark a test `slow` only when it renders reference
images and asserts likeness, readability or plot-cost floors through the real
convert or simulate path. Use `pytestmark = pytest.mark.slow` when the whole
module is a gate and `@pytest.mark.slow` when the module also holds fast checks;
leave measurement-helper modules such as `test_gate_measures.py` fast.

Both explicit filters replace the default cleanly:

```bash
uv run pytest -m slow                 # quality gates only
uv run pytest -m 'slow or not slow'   # everything, as nightly and CI on main run it
```

### Test Naming
- `test_<function>_<scenario>_<expected>`
- Example: `test_simplify_lines_zero_tolerance_returns_original`

### Fixtures
- `@pytest.fixture(scope="session")` for expensive resources (large images)
- `tmp_path` for all file I/O
- Golden files in `tests/fixtures/golden/` — compare with `filecmp` or normalized XML

### Coverage Targets
| Module Type | Target |
|-------------|--------|
| Core logic (geometry, drawing, filters) | ≥90% |
| CLI commands | ≥80% |
| Config / presets | ≥80% |
| Overall | ≥85% |

---

## Git & PR Conventions

See "Git and pull requests" in AGENTS.md.

---

## Dependency Management

### Adding a Dependency
1. Justify in PR: why not stdlib / existing dep?
2. Prefer pure-Python or manylinux wheels
3. Add to `pyproject.toml` `[project.optional-dependencies]` if optional
4. Update `uv.lock` via `uv lock`
5. Document in `docs/CONVENTIONS.md` if runtime behavior changes

### Pinning
- Direct deps: `>=min,<next-major` (e.g., `pillow>=10,<11`)
- Lock file (`uv.lock`) committed
- `uv sync --frozen` in CI
- Updates arrive as Dependabot pull requests (weekly); how to handle them: `CONTRIBUTING.md`, "Dependency updates"

---

## Configuration Files

### `pyproject.toml` Structure
```toml
[project]
name = "penpath"
version = "0.1.0"
description = "Photo to plottable SVG CLI"
readme = "README.md"
requires-python = ">=3.11,<3.14"
license = "GPL-3.0-or-later"
license-files = ["LICENSE"]
authors = [
    {name = "Sergio Merino", email = "sergio.merino.a@gmail.com"}
]
classifiers = [
    "Development Status :: 3 - Alpha",
    "Intended Audience :: Developers",
    "License :: OSI Approved :: GNU General Public License v3 or later (GPLv3+)",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
]
dependencies = [
    "typer>=0.12,<1",
    "click>=8,<9",
    "rich>=13,<14",
    "pillow>=11,<12",
    "numpy>=1.26,<2",
    "shapely>=2,<3",
    "svgwrite>=1.4,<2",
    "pyyaml>=6,<7",
    "pydantic>=2,<3",
    "pydantic-settings>=2,<3",
    "tomli-w>=1,<2",
]

[project.optional-dependencies]
dev = ["ruff", "mypy", "pytest", "pytest-cov", "pre-commit", "hatch"]
test = ["vpype>=1.15"]
vpype = ["vpype>=1.15"]
docs = ["mkdocs", "mkdocs-material"]

[tool.ruff]
line-length = 100
target-version = "py311"
[tool.ruff.lint]
select = ["E", "F", "I", "N", "W", "UP", "B", "C4", "T20", "PTH", "SIM", "RUF"]
ignore = ["D"]  # docstrings handled separately

[tool.mypy]
strict = true
warn_return_any = true
warn_unused_ignores = true

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
addopts = "-vs --strict-markers -m 'not slow'"
markers = [
    "slow: full-render likeness, readability and plot-cost gates",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
```

---

## Versioning & Releases

- **Scheme**: SemVer (MAJOR.MINOR.PATCH)
- **Pre-1.0**: Minor = breaking, Patch = fix/feature
- **Release**: Git tag `vX.Y.Z` → GitHub Action builds wheel → PyPI trusted publishing

---

## Security

- No secrets in code, config, or tests
- `vpype` CLI invoked via `subprocess.run` with explicit args (no shell=True)
- User-provided paths validated (exist, readable, within allowed dirs)
- Dependency scanning: `uv audit` in CI

---

## Accessibility (CLI Output)

- `rich` for colors, progress, tables — auto-disables on non-TTY
- `--no-color` flag respected
- `--quiet` / `--verbose` for log levels
- Error messages: actionable, suggest fix, include `--help` hint