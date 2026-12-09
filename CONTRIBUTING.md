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
uv sync --extra dev --extra vpype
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

By contributing you agree that your work is released under the project's
licence, GPL-3.0-or-later.
