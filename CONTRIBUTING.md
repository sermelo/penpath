# Contributing to penpath

Thanks for helping! Bug reports, plots that came out wrong, new drawing
styles and documentation fixes are all welcome.

- **Report a problem** in [GitHub Issues](https://github.com/sermelo/penpath/issues):
  the command you ran, the input image if you can share it, and what you
  expected to see.
- **Change code or docs** with a pull request against `main`.

## Set up

```bash
git clone https://github.com/sermelo/penpath.git
cd penpath
uv sync --extra dev
uv run pre-commit install   # optional: run the fast checks on every commit
```

## Before you open a pull request

All of these must pass; CI runs the same checks:

```bash
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy --strict src
uv run vulture
uv run pylint src/penpath          # duplicated code only
uv run pytest tests/unit tests/integration
```

Keep pull requests small (under about 400 changed lines), use
[Conventional Commits](https://www.conventionalcommits.org/) titles, add a
test for every behaviour change and a `CHANGELOG.md` entry for anything a
user notices. The full rules (code style, docstrings, typing, tests,
tolerances) are in [AGENTS.md](AGENTS.md), [docs/CONVENTIONS.md](docs/CONVENTIONS.md)
and [docs/TESTING.md](docs/TESTING.md).

## Downloadable apps

`.github/workflows/apps.yml` builds the Windows, macOS and Linux apps with
PyInstaller (`packaging/penpath.spec`), runs the smoke test and a drawing in
the GUI with each one, and on a `v*` tag attaches them to the GitHub Release.
Start it by hand from the Actions tab to try a build. Locally:

```bash
uv sync --extra gui --extra ml --group apps
uv run pyinstaller --noconfirm --workpath build packaging/penpath.spec
dist/penpath/penpath --self-test docs/images/sources/owl.jpg /tmp
```

A library that loads files or modules by name may work with pip and fail in
the app: add it to the recipe.

## Dependency updates

Dependabot (`.github/dependabot.yml`) checks every Monday for new
versions of the Python dependencies (`uv.lock`, and the ranges in
`pyproject.toml` when a range blocks a release) and of the GitHub
Actions in `.github/workflows/`. Minor and patch updates come as one
grouped pull request per ecosystem; each major update gets its own.

- **Merging stays manual**: the maintainer merges a Dependabot pull
  request once the five required checks are green and the branch is up
  to date (`AGENTS.md`, "CI and branch protection"). No auto-merge.
- **Read the slow gates after the merge.** Likeness and multi-pen gates
  run only on pushes to `main`; if one turns red, fix or revert at once.
- **Byte-checked outputs may move** with a `vpype`, `numpy`, `shapely`,
  `scikit-image` or `pillow` bump. If the golden-file tests or the smoke
  test fail, look at the new output first (open the SVG, compare the
  preview). Only when the change is harmless, regenerate the references
  in the same pull request (`uv run pytest tests/integration
  --update-golden`, and `uv run python scripts/smoke_test.py
  --print-hashes` for `EXPECTED` in `scripts/smoke_test.py`) and say why
  in a comment. A visible change in drawings needs a `CHANGELOG.md`
  entry, or an `ignore` entry in `dependabot.yml` for that version.
- **The `Visual diff` check** shows which drawings a bump changes (the
  report is in the job summary: Dependabot's token can't comment). Look at
  its sheet; if the change is fine, add the `visual-change` label.
- **Python 3.11 stays supported**: `uv lock` resolves for the whole
  `requires-python` range, so a version that drops 3.11 is only used on
  newer Pythons. Check that the `Older Python (3.11)` job is green and
  that the lock's 3.11 entries didn't change major.

By contributing you agree that your work is released under the project's
licence, GPL-3.0-or-later.
