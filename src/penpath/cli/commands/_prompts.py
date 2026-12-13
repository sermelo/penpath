"""Click callbacks for ``--point X,Y`` and ``--box L,T,R,B`` (``cutout``, ``erase``)."""

from __future__ import annotations

from typing import cast

import click


def _numbers(value: str, count: int, param: click.Parameter | None) -> tuple[float, ...]:
    try:
        numbers = tuple(float(part) for part in value.split(","))
    except ValueError:
        numbers = ()
    if len(numbers) != count:
        shape = "X,Y" if count == 2 else "LEFT,TOP,RIGHT,BOTTOM"
        raise click.BadParameter(f"expected {shape} in pixels, got {value!r}", param=param)
    return numbers


def parse_points(
    _ctx: click.Context, param: click.Parameter, values: tuple[str, ...]
) -> list[tuple[float, float]]:
    """Read repeated ``X,Y`` values as pixel points."""
    return [cast("tuple[float, float]", _numbers(value, 2, param)) for value in values]


def parse_box(
    _ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[float, float, float, float] | None:
    """Read ``LEFT,TOP,RIGHT,BOTTOM`` as a pixel box."""
    if value is None:
        return None
    return cast("tuple[float, float, float, float]", _numbers(value, 4, param))
