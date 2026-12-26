"""Suggested groups and styles of a photo's parts (#469)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from PIL import Image

from penpath.core.models import Pen
from penpath.core.session.part_advice import suggest_groups, suggest_styles
from penpath.core.session.parts import PartGroup, groups_of_parts

HEIGHT, WIDTH = 400, 600
PEN = Pen(name="red", width_mm=0.3, color="red")


@pytest.fixture(scope="module")
def scene() -> tuple[Image.Image, np.ndarray]:
    """Sky in two halves (1, 2), speckled leaves (3, 4) and a planked wall (5)."""
    rng = np.random.default_rng(4)
    pixels = np.zeros((HEIGHT, WIDTH, 3))
    parts = np.ones((HEIGHT, WIDTH), dtype=np.int32)
    pixels[:] = (150, 190, 235)
    parts[:, WIDTH // 2 :] = 2
    grain = rng.integers(0, 2, (75, 150)).repeat(4, axis=0).repeat(4, axis=1)[:, :, None]
    leaves = np.where(grain, (90, 140, 60), (20, 45, 15))
    pixels[150:280] = leaves[:130]
    parts[150:280] = 3
    parts[150:280, 350:] = 4
    planks = np.where(np.arange(HEIGHT)[:, None, None] % 16 < 8, (170, 120, 80), (70, 40, 20))
    pixels[280:] = np.broadcast_to(planks, pixels.shape)[280:]
    parts[280:] = 5
    return Image.fromarray(pixels.astype(np.uint8)), parts


def _numbers(groups: list[PartGroup]) -> list[list[int]]:
    return [sorted(group.numbers) for group in groups]


def test_parts_that_look_alike_are_joined(scene: tuple[Image.Image, np.ndarray]) -> None:
    image, parts = scene
    before = groups_of_parts(parts)
    groups = suggest_groups(image, parts, before)
    assert _numbers(groups) == [[1, 2], [3, 4], [5]]
    assert [group.name for group in groups] == ["part 1", "part 3", "part 5"]
    assert suggest_groups(image, parts, groups) == groups


@pytest.mark.parametrize("change", [{"own": True}, {"blank": True}, {"pen": PEN}])
def test_groups_someone_decided_on_are_not_joined(
    scene: tuple[Image.Image, np.ndarray], change: dict[str, bool]
) -> None:
    image, parts = scene
    first, *others = groups_of_parts(parts)
    groups = suggest_groups(image, parts, [replace(first, **change), *others])
    assert _numbers(groups) == [[1], [2], [3, 4], [5]]


def test_styles_follow_the_texture(scene: tuple[Image.Image, np.ndarray]) -> None:
    image, parts = scene
    groups = suggest_groups(image, parts, groups_of_parts(parts))
    styled = suggest_styles(image, parts, groups, main_style="contour")
    assert [(group.blank, group.style) for group in styled] == [
        (True, None),
        (False, "patch_hatch"),
        (False, "hatch"),
    ]
    assert suggest_styles(image, parts, groups, main_style="hatch")[2].style is None
    chosen = [replace(group, style="spiral") for group in groups]
    assert suggest_styles(image, parts, chosen) == chosen


def test_a_photo_is_never_all_paper() -> None:
    parts = np.ones((60, 80), dtype=np.int32)
    groups = groups_of_parts(parts)
    assert suggest_styles(Image.new("RGB", (80, 60), "grey"), parts, groups) == groups


def test_a_speck_is_left_alone(scene: tuple[Image.Image, np.ndarray]) -> None:
    """A part too small to see at the measuring size does not break anything."""
    image, parts = scene
    parts = parts.repeat(3, axis=0).repeat(3, axis=1)
    parts[600, 600] = 6
    big = image.resize((WIDTH * 3, HEIGHT * 3), Image.Resampling.NEAREST)
    groups = suggest_groups(big, parts, groups_of_parts(parts))
    assert [6] in _numbers(groups)
    assert suggest_styles(big, parts, groups, "hatch")[-1].plain
