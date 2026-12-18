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
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.load import load_image
from penpath.core.models import ImageRef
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


def _apply_image(
    session: Session,
    folder: str | Path,
    result: Image.Image,
    params: Mapping[str, object],
    label: str,
    reset: Mapping[str, object] | None = None,
) -> Node:
    """Store ``result`` and add an image node pointing at it."""
    project = session.active.draft()
    source = str(project.image.path)
    path = add_asset(folder, result)
    fields = {**project.image.model_dump(), "path": path, **(reset or {})}
    project.image = ImageRef.model_validate(fields)
    return session.apply("image", project, {**params, "source": source}, label=label)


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
    if not rotate and box is None:
        raise SessionError("crop/rotate needs an angle or a box")
    image = current_image(session.active)
    turns = rotate / 90.0
    if turns.is_integer():
        image = image.rotate(rotate, expand=True)
    else:
        fill = (255, 255, 255, 0) if image.mode in {"RGBA", "LA"} else "white"
        image = image.convert("RGBA" if image.mode in {"RGBA", "LA"} else "RGB")
        image = image.rotate(rotate, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=fill)
    if box is not None:
        left, top, right, bottom = (int(v) for v in box)
        if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
            raise SessionError(
                f"crop box {tuple(box)} is outside the {image.width}x{image.height} picture "
                "or has no area"
            )
        image = image.crop((left, top, right, bottom))
    params: dict[str, object] = {"step": "crop_rotate", "rotate": rotate}
    if box is not None:
        params["box"] = [int(v) for v in box]
    label = "crop" if not rotate else ("rotate" if box is None else "crop + rotate")
    return _apply_image(session, folder, image, params, label)


# -- background removal ---------------------------------------------------------------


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
    from penpath.core.image.cutout import apply_mask, refine_edges, subject_mask

    image = current_image(session.active)
    params: dict[str, object] = {"step": "cutout", "refine": refine}
    if points or exclude or box is not None:
        from penpath.core.image.prompt_mask import MASK_SIZE, prompt_mask

        mask = prompt_mask(
            image,
            list(points),
            exclude=list(exclude),
            box=box,
            part=part,
            download=download,
            progress=progress,
        )
        if refine:
            mask = refine_edges(mask, image, model_size=MASK_SIZE)
        params.update(
            points=[list(p) for p in points],
            exclude=[list(p) for p in exclude],
            box=list(box) if box is not None else None,
            part=part,
        )
        label = "cut out (marked)"
    else:
        mask = subject_mask(image, subject, refine=refine, download=download, progress=progress)
        params["subject"] = subject
        label = f"cut out ({subject})"
    return _apply_image(
        session, folder, apply_mask(image, mask), params, label, {"remove_background": None}
    )


# -- erase -------------------------------------------------------------------------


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
    from penpath.core.image.inpaint import erase as erase_image

    image = current_image(session.active)
    region = (
        np.asarray(mask.convert("L")) >= 128 if isinstance(mask, Image.Image) else np.asarray(mask)
    )
    if region.shape != (image.height, image.width):
        raise SessionError(
            f"mask is {region.shape[1]}x{region.shape[0]}, the picture {image.width}x{image.height}"
        )
    mask_path = add_asset(folder, Image.fromarray(region.astype(np.uint8) * 255))
    result = erase_image(image, region, grow=grow, download=download, progress=progress)
    params = {"step": "erase", "mask": str(mask_path), "grow": grow}
    return _apply_image(session, folder, result, params, "erase")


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
    from penpath.core.image.upscale import upscale as upscale_image

    result = upscale_image(current_image(session.active), download=download, progress=progress)
    return _apply_image(
        session, folder, result, {"step": "upscale"}, "upscale 4x", {"upscale": None}
    )


def denoise(
    session: Session, folder: str | Path, *, strength: float = 1.0, chroma: float = 2.0
) -> Node:
    """Remove grain (NL-means, as the ``denoise`` filter), as a new image node.

    Transparency (from a cut-out) is kept as it was.
    """
    from penpath.core.image.denoise import denoise as denoise_image

    image = current_image(session.active)
    result = denoise_image(image.convert("RGB"), strength=strength, chroma=chroma)
    if "A" in image.getbands():
        result.putalpha(image.getchannel("A"))
    params = {"step": "denoise", "strength": strength, "chroma": chroma}
    return _apply_image(session, folder, result, params, "denoise")


__all__ = [
    "add_asset",
    "crop_rotate",
    "current_image",
    "cutout",
    "denoise",
    "erase",
    "png_bytes",
    "upscale",
]
