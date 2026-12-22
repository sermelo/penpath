"""Pytest configuration for penpath tests."""

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# xdist workers start with stdout on NUL, which Windows calls a terminal: Rich
# would colour the output of every command (Rich reads this variable).
os.environ.setdefault("TTY_COMPATIBLE", "0")

src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

try:  # property-based tests (#397): fixed examples by default, random ones nightly
    from hypothesis import HealthCheck, settings

    settings.register_profile(
        "ci",
        max_examples=8,
        derandomize=True,  # the same examples on every run: a PR never fails by chance
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
        print_blob=True,
    )
    settings.register_profile(
        "nightly",
        max_examples=150,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
        print_blob=True,
    )
    settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
except ImportError:  # the property tests skip without hypothesis
    pass


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="Regenerate golden files instead of comparing against them",
    )


@pytest.fixture
def update_golden(pytestconfig: pytest.Config) -> bool:
    """Whether this run was explicitly asked to regenerate golden files."""
    return bool(
        pytestconfig.getoption("--update-golden")
        or os.environ.get("PENPATH_UPDATE_GOLDEN", "") not in ("", "0", "false")
    )


@pytest.fixture(autouse=True)
def _restore_pfm_registries() -> Iterator[None]:
    """Undo PFMs and presets that a test registers in the global registries.

    Some tests register spy PFMs; without this they leak into later tests in
    the same process (the nightly runs unit and integration tests together),
    and tests that list every PFM or preset id then see the extra entries.
    """
    from penpath.core.drawing import registry as registry_module
    from penpath.presets import pfms as presets_module

    registry = registry_module.get_registry()
    pfms = dict(registry._pfms)
    descriptions = dict(registry._descriptions)
    extra_presets = dict(presets_module._EXTRA_PFM_PRESETS)
    yield
    registry._pfms.clear()
    registry._pfms.update(pfms)
    registry._descriptions.clear()
    registry._descriptions.update(descriptions)
    presets_module._EXTRA_PFM_PRESETS.clear()
    presets_module._EXTRA_PFM_PRESETS.update(extra_presets)
