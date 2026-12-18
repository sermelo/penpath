"""Run a ``-f`` filter pipeline on an image the way ``penpath convert`` does.

:func:`apply_filters` is the filter stage of :func:`penpath.core.convert.draw_project`
on its own, so a caller (the GUI, a notebook) can show the prepared image after
any filter step without drawing. ``convert`` calls this function; there is no
second implementation.

The input is the colour image. Steps that read colour still see it:

- ``hue`` (and ``soft_background`` with more than one pen) runs on the colour
  image before the split by pen, wherever it sits in the pipeline;
- with one pen, the leading colour-to-grey steps (``channel_mix``,
  ``grayscale:method=...``) run on the colour image before the luminance split;
- every other step runs on each pen's grey image, in pipeline order.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.pipeline import FilterPipeline, FilterStep
from penpath.core.image.separate import separate_palette
from penpath.core.models import Pen

COLOUR_TO_GREY_FILTERS = frozenset({"grayscale", "channel_mix"})
"""Filters that turn colour into grey; with one pen, leading ones see the colour photo."""

_AUTO_MASKS = frozenset({"people", "any"})


def _no_message(_text: str) -> None:
    """Discard a progress message."""


def split_colour_steps(steps: list[FilterStep]) -> tuple[FilterPipeline, FilterPipeline]:
    """Split off the leading colour-to-grey steps (disabled steps in between go with them)."""
    lead = 0
    while lead < len(steps) and (
        steps[lead].name in COLOUR_TO_GREY_FILTERS or not steps[lead].enabled
    ):
        lead += 1
    return FilterPipeline(steps=steps[:lead]), FilterPipeline(steps=steps[lead:])


def _check_resolved(pipeline: FilterPipeline) -> None:
    """Reject ``depth=auto`` / ``mask=people|any``: they need the source file to resolve."""
    for step in pipeline.steps:
        if not step.enabled:
            continue
        if step.kwargs.get("depth") == "auto":
            raise ValueError(
                f"{step.name}: depth=auto needs the photo's file; pass a depth map path "
                "(penpath depth) or use prepare_images / convert"
            )
        if step.kwargs.get("mask") in _AUTO_MASKS:
            raise ValueError(
                f"{step.name}: mask={step.kwargs['mask']} needs the photo's file; pass a "
                "mask path (penpath cutout --mask-only) or use prepare_images / convert"
            )


def apply_hue_step(
    image: Image.Image,
    step_kwargs: dict[str, object],
    pens: Sequence[Pen],
    message: Callable[[str], None] = _no_message,
    skin: NDArray[np.bool_] | None = None,
    pixels_per_mm: float | None = None,
) -> Image.Image:
    """Resolve auto/pen hue targets against the palette and shift the image."""
    from penpath.core.image.hue import auto_hue_from, hue, palette_pen_hue, pen_hue_list

    kwargs = dict(step_kwargs)
    if "from" in kwargs:
        kwargs["from_hue"] = kwargs.pop("from")
    if "to" in kwargs:
        kwargs["to_hue"] = kwargs.pop("to")
    min_chroma = float(kwargs.get("min_chroma", 12.0))  # type: ignore[arg-type]
    from_value = kwargs.get("from_hue", "auto")
    if isinstance(from_value, str) and from_value.strip().lower() == "auto":
        detected = auto_hue_from(
            image, pen_hue_list(list(pens)), min_chroma=min_chroma, far_deg=30.0
        )
        kwargs["from_hue"] = detected
        message(f"Hue shift: from=auto chose {detected:.1f} deg (Lab)")
    to_value = kwargs.get("to_hue", "auto")
    if isinstance(to_value, str) and to_value.strip().lower().startswith("pen:"):
        name = to_value.split(":", 1)[1].strip()
        target = palette_pen_hue(list(pens), name)
        kwargs["to_hue"] = target
        message(f"Hue shift: to=pen:{name} -> {target:.1f} deg (Lab)")
    if "from_hue" not in kwargs:
        kwargs["from_hue"] = "auto"
    if "to_hue" not in kwargs or str(kwargs["to_hue"]).strip().lower() == "auto":
        raise ValueError("hue needs to=DEGREES or to=pen:NAME")
    kwargs.pop("skin_mask", None)
    return hue(image, skin_mask=skin, pixels_per_mm=pixels_per_mm, **kwargs)  # type: ignore[arg-type]


def apply_filters(
    image: Image.Image,
    pipeline: FilterPipeline,
    *,
    pens: Sequence[Pen] | None = None,
    palette_split: Literal["mix", "nearest"] = "mix",
    skin: NDArray[np.bool_] | None = None,
    pixels_per_mm: float | None = None,
    message: Callable[[str], None] | None = None,
) -> list[Image.Image]:
    """Run ``pipeline`` on a colour image and return one prepared image per pen.

    This is the filter stage of ``penpath convert``: the same code, in the
    same order. ``image`` is the colour image the filters start from (in
    ``convert``, the working image after auto-equalize, the paper mask and
    the saturation boost; :func:`penpath.core.convert.prepare_images` gives
    it). Colour-reading steps see the colour image (see the module docs), the
    others run on each pen's grey image after the split by pen.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour image to prepare. It is not modified.
    pipeline : FilterPipeline
        Filters to run; disabled steps are skipped. ``depth=auto`` and
        ``mask=people|any`` must already be file paths.
    pens : Sequence[Pen] | None, optional
        Pens in palette order. ``None`` means one black pen (plain luminance).
    palette_split : {"mix", "nearest"}, optional
        How colours are split between several pens. Defaults to ``"mix"``.
    skin : numpy.ndarray | None, optional
        Skin mask (image size) for the split and ``hue``; ``convert`` passes
        its portrait skin mask with a palette and ``None`` with one pen.
    pixels_per_mm : float | None, optional
        Working-image pixels per millimetre, used by ``hue``.
    message : Callable[[str], None] | None, optional
        Receives progress messages (the ``hue`` choices).

    Returns
    -------
    list[PIL.Image.Image]
        One greyscale image per pen, in ``pens`` order.

    Raises
    ------
    ValueError
        If a step still holds ``depth=auto`` or ``mask=people|any``, or a
        ``hue`` step has no target.
    """
    _check_resolved(pipeline)
    pen_list = list(pens) if pens is not None else [Pen(name="black", width_mm=0.5)]
    say = message if message is not None else _no_message
    early_indices = [
        index
        for index, step in enumerate(pipeline.steps)
        if step.enabled
        and (step.name == "hue" or (len(pen_list) > 1 and step.name == "soft_background"))
    ]
    if early_indices:
        from penpath.core.image.filters import soft_background

        for index in early_indices:
            step = pipeline.steps[index]
            if step.name == "hue":
                image = apply_hue_step(image, step.kwargs, pen_list, say, skin, pixels_per_mm)
            else:
                image = soft_background(image, **step.kwargs, palette_mode=True)
        pipeline = FilterPipeline(
            steps=[step for index, step in enumerate(pipeline.steps) if index not in early_indices]
        )
    if len(pen_list) == 1:
        head, pipeline = split_colour_steps(pipeline.steps)
        if any(step.enabled for step in head.steps):
            image = head.apply(image)
    pen_images = separate_palette(image, pen_list, palette_split, skin=skin)
    return [pipeline.apply(img) for _, img in pen_images]


__all__ = ["COLOUR_TO_GREY_FILTERS", "apply_filters", "apply_hue_step", "split_colour_steps"]
