#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

time_bin="${PENPATH_NIGHTLY_TIME:-/usr/bin/time}"
# Property-based tests run many random examples here; PR CI runs a fixed few (#397).
export HYPOTHESIS_PROFILE="${HYPOTHESIS_PROFILE:-nightly}"

uv sync --python 3.13 --extra dev --extra vpype
uv pip install pytest pytest-cov

"$time_bin" -f 'penpath convert wall time: %e s' \
  uv run penpath convert tests/fixtures/images/reference/photo.jpg \
    -o /tmp/nightly-photo.svg --pfm-setting seed=42 --quiet

uv run pytest tests/unit tests/integration -vs -m 'slow or not slow'
