"""Image steps that make a new picture, stored once in the session (#337, for #237).

Crop/rotate, background removal, erase, upscale and denoise each read the
active node's picture, write the result to the session's ``assets/`` folder
under its content hash, and add an ``image`` node whose project points at that
file. An exported project therefore stays reproducible from the CLI: it names
an ordinary PNG. The step's parameters (``step``, the choices made, the input
picture) are kept on the node for display and replay; masks drawn by the user
(erase) are stored as assets too, so the parameters stay JSON.

Crop/rotate is a GUI-only step (decided on #237): it lives here, not in the
CLI. The other steps call the same functions as ``penpath cutout``,
``penpath erase``, ``penpath upscale`` and the ``denoise`` filter.

Each step is two halves, so a window can run the slow one off its own thread:
:func:`compute` makes the new picture from a picture and the step's parameters
(no session involved), and :func:`apply_result` stores it and adds the node.
:func:`rerun_stale` runs a step that a replay marked ``stale`` again
(#338); :func:`missing_models` lists the model files a step still has to
download.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps

from penpath.core.image.depth_model import ModelError, ModelFile, model_path
from penpath.core.image.load import load_image
from penpath.core.models import ImageRef, StyleLayer
from penpath.core.session.store import write_bytes_atomic
from penpath.core.session.tree import Node, Session, SessionError

Progress = Callable[[int, int], None]
"""Model download progress: ``(bytes_done, bytes_total)``."""

ASSETS = "assets"


# -- assets ------------------------------------------------------------------------


def png_bytes(image: Image.Image) -> bytes:
    """Encode a picture as PNG with no metadata, so equal pixels give equal bytes."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def add_asset(folder: str | Path, image: Image.Image) -> Path:
    """Store a picture in the session's ``assets/`` by content hash; return its path.

    Storing the same pixels twice writes one file.

    Parameters
    ----------
    folder : str | Path
        The session folder.
    image : PIL.Image.Image
        The picture to store.

    Returns
    -------
    Path
        Absolute path of ``assets/<sha256 prefix>.png``.
    """
    data = png_bytes(image)
    path = (Path(folder) / ASSETS / f"{hashlib.sha256(data).hexdigest()[:20]}.png").resolve()
    if not path.exists():
        write_bytes_atomic(path, data)
    return path


def current_image(node: Node) -> Image.Image:
    """Load a node's picture as ``penpath convert`` would (EXIF orientation applied).

    Raises
    ------
    SessionError
        If the node's snapshot did not validate.
    """
    image = node.draft().image
    return load_image(image.path, auto_orient=image.auto_orient)


@dataclass(frozen=True)
class ImageResult:
    """A step's new picture, before it is stored: what :func:`apply_result` records."""

    image: Image.Image
    params: dict[str, object]
    """The step's parameters, ``step`` first (``cutout``, ``erase``, ...)."""
    label: str
    reset: dict[str, object] = field(default_factory=dict)
    """Image settings the step makes unnecessary (``remove_background``, ``upscale``)."""
    mask: NDArray[np.float64] | None = None
    """The mask a cut-out used (0-1, at the picture's size), for a mask view."""


STEPS = ("crop_rotate", "cutout", "erase", "upscale", "denoise")
"""The image steps :func:`compute` knows (``params["step"]``)."""


def apply_result(session: Session, folder: str | Path, result: ImageResult) -> Node:
    """Store ``result``'s picture in ``assets/`` and add an image node on the active node."""
    project = session.active.draft()
    source = str(project.image.path)
    path = add_asset(folder, result.image)
    fields = {**project.image.model_dump(), "path": path, **result.reset}
    if result.params.get("step") == "crop_rotate" and project.layers:
        size = current_image(session.active).size
        project.layers = _cropped_layers(project.layers, folder, size, result.params)
    project.image = ImageRef.model_validate(fields)
    return session.apply("image", project, {**result.params, "source": source}, label=result.label)


def compute(
    image: Image.Image,
    params: Mapping[str, object],
    *,
    download: bool = True,
    progress: Progress | None = None,
) -> ImageResult:
    """Make a step's new picture from ``image`` and its parameters (no session involved).

    Safe to call off the GUI thread; inside a :func:`penpath.core.cancel.cancel_scope`
    the model runs stop when asked.

    Parameters
    ----------
    image : PIL.Image.Image
        The input picture (the active node's, see :func:`current_image`).
    params : Mapping[str, object]
        ``step`` and its parameters, as a node of that step records them.
    download : bool, optional
        Download a missing model (else :class:`ModelError`).
    progress : Progress | None, optional
        Download progress.

    Raises
    ------
    SessionError
        For an unknown step or parameters the step refuses.
    penpath.core.image.depth_model.ModelError
        If the ``ml`` extra or a model is missing.
    """
    step = params.get("step")
    if step == "crop_rotate":
        return _crop_rotate(image, params)
    if step == "cutout":
        return _cutout(image, params, download, progress)
    if step == "erase":
        return _erase(image, params, download, progress)
    if step == "upscale":
        from penpath.core.image.upscale import upscale as upscale_image

        result = upscale_image(image, download=download, progress=progress)
        return ImageResult(result, {"step": "upscale"}, "upscale 4x", {"upscale": None})
    if step == "denoise":
        return _denoise(image, params)
    raise SessionError(f"unknown image step {step!r}")


def _clean(params: Mapping[str, object]) -> dict[str, object]:
    """Parameters without what :func:`apply_result` and replay add."""
    return {k: v for k, v in params.items() if k not in ("source", "replay")}


def missing_models(params: Mapping[str, object]) -> list[ModelFile]:
    """Model files a step needs that are not downloaded yet (name, size, licence).

    Crop/rotate and denoise need none.
    """
    return [m for m in models_for(params) if not _downloaded(m)]


def models_for(params: Mapping[str, object]) -> list[ModelFile]:
    """Model files a step loads."""
    step = params.get("step")
    if step == "cutout":
        if _prompted(params):
            from penpath.core.image.prompt_mask import DECODER_MODEL, ENCODER_MODEL

            return [ENCODER_MODEL, DECODER_MODEL]
        from penpath.core.image.cutout import MODELS

        return [MODELS[cast("Any", params.get("subject", "people"))].file]
    if step == "erase":
        from penpath.core.image.inpaint import LAMA_MODEL

        return [LAMA_MODEL]
    if step == "upscale":
        from penpath.core.image.upscale import UPSCALE_MODEL

        return [UPSCALE_MODEL]
    return []


def _downloaded(model: ModelFile) -> bool:
    try:
        model_path(model, download=False)
    except ModelError:  # not there yet
        return False
    return True


def download_models(models: Sequence[ModelFile], progress: Progress | None = None) -> None:
    """Download model files (each checked against its checksum); progress over all of them.

    Raises
    ------
    penpath.core.image.depth_model.ModelError
        If a download fails or does not match its checksum.
    """
    total = sum(m.size_bytes for m in models)
    done = 0
    for model in models:

        def step(now: int, _size: int, before: int = done) -> None:
            if progress is not None:
                progress(before + now, total)

        model_path(model, download=True, progress=step)
        done += model.size_bytes


# -- crop / rotate -------------------------------------------------------------------


def crop_rotate(
    session: Session,
    folder: str | Path,
    *,
    rotate: float = 0.0,
    box: Sequence[int] | None = None,
) -> Node:
    """Rotate the picture, then crop it, as a new image node.

    Parameters
    ----------
    session : Session
        The session; the active node's picture is the input.
    folder : str | Path
        The session folder (for ``assets/``).
    rotate : float, optional
        Degrees counter-clockwise. Multiples of 90 are exact; other angles
        grow the canvas to keep every pixel and fill the corners with white
        (transparent for a picture with transparency).
    box : sequence of 4 ints | None, optional
        ``(left, top, right, bottom)`` in pixels of the rotated picture.

    Returns
    -------
    Node
        The new, active node.

    Raises
    ------
    SessionError
        For no change at all, or a box outside the picture or with no area.
    """
    params: dict[str, object] = {"step": "crop_rotate", "rotate": rotate}
    if box is not None:
        params["box"] = [int(v) for v in box]
    result = compute(current_image(session.active), params)
    return apply_result(session, folder, result)


def rotated(image: Image.Image, rotate: float) -> Image.Image:
    """Rotate a picture as crop/rotate does (counter-clockwise; the canvas grows to fit)."""
    if (rotate / 90.0).is_integer():
        return image.rotate(rotate, expand=True)
    fill = (255, 255, 255, 0) if image.mode in {"RGBA", "LA"} else "white"
    image = image.convert("RGBA" if image.mode in {"RGBA", "LA"} else "RGB")
    return image.rotate(rotate, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=fill)


def _crop_rotate(image: Image.Image, params: Mapping[str, object]) -> ImageResult:
    rotate = float(cast("float", params.get("rotate", 0.0)))
    box = cast("Sequence[int] | None", params.get("box"))
    if not rotate and box is None:
        raise SessionError("crop/rotate needs an angle or a box")
    image = rotated(image, rotate)
    if box is not None:
        left, top, right, bottom = (int(v) for v in box)
        if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
            raise SessionError(
                f"crop box {tuple(box)} is outside the {image.width}x{image.height} picture "
                "or has no area"
            )
        image = image.crop((left, top, right, bottom))
    out: dict[str, object] = {"step": "crop_rotate", "rotate": params.get("rotate", 0.0)}
    if box is not None:
        out["box"] = [int(v) for v in box]
    label = "crop" if not rotate else ("rotate" if box is None else "crop + rotate")
    return ImageResult(image, out, label)


def _cropped_layers(
    layers: Sequence[StyleLayer],
    folder: str | Path,
    size: tuple[int, int],
    params: Mapping[str, object],
) -> list[StyleLayer]:
    """Give the masks of region layers the crop their picture got; drop what is cut away."""
    from penpath.core.image.cutout import MODELS, load_mask

    cropped = []
    for layer in layers:
        masks: list[str] = []
        for mask in layer.masks:
            if mask in MODELS:  # found again in the new picture
                masks.append(mask)
                continue
            # Black = inside here: the corners a rotation adds are white, so outside.
            inverse = Image.fromarray(((1.0 - load_mask(mask, size)) * 255).astype(np.uint8))
            inside = ImageOps.invert(_crop_rotate(inverse, params).image.convert("L"))
            if np.asarray(inside).max() >= 128:
                masks.append(str(add_asset(folder, inside)))
        if masks:
            cropped.append(layer.model_copy(update={"masks": masks}))
    return cropped


# -- background removal ---------------------------------------------------------------


def _prompted(params: Mapping[str, object]) -> bool:
    return bool(params.get("points") or params.get("exclude") or params.get("box") is not None)


def cutout_params(
    *,
    subject: Literal["people", "any"] = "people",
    points: Sequence[tuple[float, float]] = (),
    exclude: Sequence[tuple[float, float]] = (),
    box: tuple[float, float, float, float] | None = None,
    part: Literal["auto", "whole", "part", "detail"] = "auto",
    refine: bool = True,
) -> dict[str, object]:
    """Return a cut-out's parameters as its node records them."""
    params: dict[str, object] = {"step": "cutout", "refine": refine}
    if points or exclude or box is not None:
        params.update(
            points=[list(p) for p in points],
            exclude=[list(p) for p in exclude],
            box=list(box) if box is not None else None,
            part=part,
        )
    else:
        params["subject"] = subject
    return params


def cutout_mask(
    image: Image.Image,
    params: Mapping[str, object],
    *,
    download: bool = True,
    progress: Progress | None = None,
) -> NDArray[np.float64]:
    """Return the mask a cut-out with these parameters keeps (0-1, at the picture's size)."""
    from penpath.core.image.cutout import refine_edges, subject_mask

    refine = bool(params.get("refine", True))
    if _prompted(params):
        from penpath.core.image.prompt_mask import MASK_SIZE, prompt_mask

        points = [tuple(p) for p in cast("list[list[float]]", params.get("points") or [])]
        exclude = [tuple(p) for p in cast("list[list[float]]", params.get("exclude") or [])]
        box = params.get("box")
        mask = prompt_mask(
            image,
            cast("Any", points),
            exclude=cast("Any", exclude),
            box=cast("Any", tuple(cast("list[float]", box)) if box is not None else None),
            part=cast("Any", params.get("part", "auto")),
            download=download,
            progress=progress,
        )
        if refine:
            mask = refine_edges(mask, image, model_size=MASK_SIZE)
        return mask
    subject = cast("Any", params.get("subject", "people"))
    return subject_mask(image, subject, refine=refine, download=download, progress=progress)


def _cutout(
    image: Image.Image, params: Mapping[str, object], download: bool, progress: Progress | None
) -> ImageResult:
    from penpath.core.image.cutout import apply_mask

    mask = cutout_mask(image, params, download=download, progress=progress)
    clean = _clean(params)
    label = "cut out (marked)" if _prompted(params) else f"cut out ({clean.get('subject')})"
    return ImageResult(
        apply_mask(image, mask), clean, label, {"remove_background": None}, np.asarray(mask)
    )


def cutout(
    session: Session,
    folder: str | Path,
    *,
    subject: Literal["people", "any"] = "people",
    points: Sequence[tuple[float, float]] = (),
    exclude: Sequence[tuple[float, float]] = (),
    box: tuple[float, float, float, float] | None = None,
    part: Literal["auto", "whole", "part", "detail"] = "auto",
    refine: bool = True,
    download: bool = True,
    progress: Progress | None = None,
) -> Node:
    """Remove the background, as ``penpath cutout`` does, as a new image node.

    With no points or box the subject model (``people`` U²-Net, ``any``
    IS-Net) finds the subject; with points or a box MobileSAM cuts the object
    they mark. The result is a PNG with the background transparent, which
    ``convert`` treats as paper. ``image.remove_background`` is cleared so the
    cut is not made twice.

    Raises
    ------
    penpath.core.image.depth_model.ModelError
        If the ``ml`` extra or the model is missing.
    """
    params = cutout_params(
        subject=subject, points=points, exclude=exclude, box=box, part=part, refine=refine
    )
    result = compute(current_image(session.active), params, download=download, progress=progress)
    return apply_result(session, folder, result)


# -- erase -------------------------------------------------------------------------


def erase_params(
    folder: str | Path, mask: NDArray[np.bool_] | Image.Image, *, grow: int | None = None
) -> dict[str, object]:
    """Store a painted mask (white or True = erase) as an asset; return the step's parameters."""
    region = (
        np.asarray(mask.convert("L")) >= 128 if isinstance(mask, Image.Image) else np.asarray(mask)
    )
    path = add_asset(folder, Image.fromarray(region.astype(np.uint8) * 255))
    return {"step": "erase", "mask": str(path), "grow": grow}


def _erase(
    image: Image.Image, params: Mapping[str, object], download: bool, progress: Progress | None
) -> ImageResult:
    from penpath.core.image.inpaint import erase as erase_image

    with Image.open(str(params["mask"])) as picture:
        region = np.asarray(picture.convert("L")) >= 128
    if region.shape != (image.height, image.width):
        raise SessionError(
            f"mask is {region.shape[1]}x{region.shape[0]}, the picture {image.width}x{image.height}"
        )
    grow = cast("int | None", params.get("grow"))
    result = erase_image(image, region, grow=grow, download=download, progress=progress)
    return ImageResult(result, _clean(params), "erase")


def erase(
    session: Session,
    folder: str | Path,
    mask: NDArray[np.bool_] | Image.Image,
    *,
    grow: int | None = None,
    download: bool = True,
    progress: Progress | None = None,
) -> Node:
    """Fill a painted region with plausible background (LaMa), as a new image node.

    The mask (white or True = erase) is stored as an asset too, and its path
    is in the step's parameters.

    Raises
    ------
    SessionError
        If the mask's size differs from the picture's.
    penpath.core.image.depth_model.ModelError
        If the ``ml`` extra or the model is missing.
    """
    params = erase_params(folder, mask, grow=grow)
    result = compute(current_image(session.active), params, download=download, progress=progress)
    return apply_result(session, folder, result)


# -- upscale / denoise ---------------------------------------------------------------


def upscale(
    session: Session,
    folder: str | Path,
    *,
    download: bool = True,
    progress: Progress | None = None,
) -> Node:
    """Enlarge the picture 4x (Real-ESRGAN), as a new image node.

    ``image.upscale`` is cleared so ``convert`` does not enlarge it again.

    Raises
    ------
    penpath.core.image.depth_model.ModelError
        If the ``ml`` extra or the model is missing, or the picture is too big.
    """
    result = compute(
        current_image(session.active), {"step": "upscale"}, download=download, progress=progress
    )
    return apply_result(session, folder, result)


def _denoise(image: Image.Image, params: Mapping[str, object]) -> ImageResult:
    from penpath.core.image.denoise import denoise as denoise_image

    strength = float(cast("float", params.get("strength", 1.0)))
    chroma = float(cast("float", params.get("chroma", 2.0)))
    result = denoise_image(image.convert("RGB"), strength=strength, chroma=chroma)
    if "A" in image.getbands():
        result.putalpha(image.getchannel("A"))
    return ImageResult(
        result, {"step": "denoise", "strength": strength, "chroma": chroma}, "denoise"
    )


def denoise(
    session: Session, folder: str | Path, *, strength: float = 1.0, chroma: float = 2.0
) -> Node:
    """Remove grain (NL-means, as the ``denoise`` filter), as a new image node.

    Transparency (from a cut-out) is kept as it was.
    """
    params = {"step": "denoise", "strength": strength, "chroma": chroma}
    return apply_result(session, folder, compute(current_image(session.active), params))


# -- stale steps (#338 replay) ---------------------------------------------------------


def needs_rerun(node: Node) -> bool:
    """Whether a replay marked this image step to be run again (its input picture changed)."""
    replay = node.params.get("replay")
    return (
        node.kind == "image"
        and node.status == "stale"
        and isinstance(replay, Mapping)
        and bool(replay.get("rerun"))
        and node.params.get("step") in STEPS
    )


def stale_on_path(session: Session, node_id: str) -> list[Node]:
    """Image steps on the way to ``node_id`` (included) that must run again, top first."""
    return [node for node in session.path(node_id) if needs_rerun(node)]


def rerun_input(session: Session, node_id: str) -> tuple[Image.Image, dict[str, object]]:
    """Return a stale step's input picture (its parent's) and its parameters, for :func:`compute`.

    Raises
    ------
    SessionError
        If the node needs no rerun, or a step above it is still stale.
    """
    node = session.node(node_id)
    if not needs_rerun(node):
        raise SessionError(f"{node.label or node.id} does not need to run again")
    above = stale_on_path(session, node_id)[:-1]
    if above:
        raise SessionError(f"run {above[0].label or above[0].id} again first")
    parent = session.node(cast("str", node.parent))
    return current_image(parent), _clean(node.params)


def store_rerun(session: Session, folder: str | Path, node_id: str, result: ImageResult) -> Node:
    """Put a rerun's picture on a stale node and on every step below that used the old one.

    The node keeps its id, place and parameters (``replay.rerun`` becomes
    ``replay.rerun_done``); its status goes back to ``new`` so the job queue
    draws it. Steps below that pointed at the old placeholder picture point at
    the new one.
    """
    node = session.node(node_id)
    if node.project is None:
        raise SessionError(f"node {node_id} has no valid project: {node.problem}")
    old = Path(node.project.image.path)
    new = add_asset(folder, result.image)
    for below in [session.node(n) for n in session.delete_plan(node_id)]:
        if below.project is not None and Path(below.project.image.path) == old:
            fields = {**below.project.image.model_dump(), "path": new}
            below.project = below.project.model_copy(
                update={"image": ImageRef.model_validate(fields)}
            )
            if below.id != node_id and below.status in ("ready", "failed", "cancelled"):
                session.set_status(below.id, "new")
    replay = dict(cast("Mapping[str, object]", node.params.get("replay", {})))
    replay.pop("rerun", None)
    replay["rerun_done"] = True
    node.params = {**node.params, "replay": replay}
    session.set_status(node_id, "new")
    return node


def rerun_stale(
    session: Session,
    folder: str | Path,
    node_id: str,
    *,
    download: bool = True,
    progress: Progress | None = None,
) -> Node:
    """Run a stale image step again from its parameters, on its parent's current picture."""
    image, params = rerun_input(session, node_id)
    result = compute(image, params, download=download, progress=progress)
    return store_rerun(session, folder, node_id, result)


__all__ = [
    "STEPS",
    "ImageResult",
    "add_asset",
    "apply_result",
    "compute",
    "crop_rotate",
    "current_image",
    "cutout",
    "cutout_mask",
    "cutout_params",
    "denoise",
    "download_models",
    "erase",
    "erase_params",
    "missing_models",
    "models_for",
    "needs_rerun",
    "png_bytes",
    "rerun_input",
    "rerun_stale",
    "rotated",
    "stale_on_path",
    "store_rerun",
    "upscale",
]
