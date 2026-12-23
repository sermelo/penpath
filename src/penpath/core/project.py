"""Project file persistence for penpath.

Provides YAML load/save functionality for Project models with round-trip safety
and human-readable output including comments.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from penpath.core.models import Project

PROJECT_FILE_VERSION = 1

# Characters YAML cannot take raw in a scalar: DEL and the C1 controls (YAML
# rejects DEL and folds NEL as a line break) and the Unicode line separators.
_UNSAFE_YAML_CHARS = frozenset(chr(code) for code in range(0x7F, 0xA0)) | {"\u2028", "\u2029"}


class ProjectLoadError(Exception):
    """Raised when a project file cannot be loaded or validated."""


class ProjectSaveError(Exception):
    """Raised when a project file cannot be saved."""


def _quote_yaml_string(value: str) -> str:
    """Return ``value`` as a YAML double-quoted scalar.

    ``json.dumps`` gives an always-valid double-quoted scalar (it escapes
    quotes, backslashes and the C0 controls), but leaves DEL, the C1 controls
    and the Unicode line separators raw, which PyYAML rejects or folds as a
    line break, so those are escaped again here.
    """
    escaped: list[str] = []
    for char in json.dumps(value, ensure_ascii=False):
        if char in _UNSAFE_YAML_CHARS:
            code = ord(char)
            escaped.append(f"\\x{code:02x}" if code <= 0xFF else f"\\u{code:04x}")
        else:
            escaped.append(char)
    return "".join(escaped)


def _needs_yaml_quotes(value: str) -> bool:
    """Say whether ``value`` must be quoted to load back as the same text.

    A plain scalar is safe only when YAML reads it back as exactly this
    string: ``yes``/``on``/``off`` would become booleans, ``2026-12-17`` a
    date, ``0x1f`` and ``12:30`` numbers, ``*x`` an alias and ``- foo`` a
    list; values with newlines, tabs or surrounding spaces change shape or
    break the line-based writer.
    """
    if not value or value != value.strip() or any(char in value for char in "\n\r\t"):
        return True
    if any(char in _UNSAFE_YAML_CHARS for char in value):
        return True
    try:
        loaded = yaml.safe_load(value)
    except yaml.YAMLError:
        return True
    return not (isinstance(loaded, str) and loaded == value)


def _yaml_scalar(value: str) -> str:
    """Return ``value`` as a YAML scalar, quoted when a plain one is unsafe."""
    return _quote_yaml_string(value) if _needs_yaml_quotes(value) else value


def _yaml_float(value: float) -> str:
    """Return ``value`` as a YAML float; ``inf``/``nan`` need their dot form."""
    if math.isnan(value):
        return ".nan"
    if math.isinf(value):
        return ".inf" if value > 0 else "-.inf"
    dumped = repr(value)
    # YAML 1.1 floats need a dot in the mantissa: repr(1e20) is "1e+20",
    # which PyYAML loads back as a string.
    if "e" in dumped and "." not in dumped:
        mantissa, exponent = dumped.split("e")
        dumped = f"{mantissa}.0e{exponent}"
    return dumped


def _dump_yaml_value(value: Any, indent: int = 0) -> list[str]:
    """Dump a YAML value as lines with proper indentation."""
    lines: list[str] = []
    prefix = "  " * indent

    if value is None:
        lines.append(f"{prefix}null")
    elif isinstance(value, bool):
        lines.append(f"{prefix}{str(value).lower()}")
    elif isinstance(value, int):
        lines.append(f"{prefix}{value}")
    elif isinstance(value, float):
        lines.append(f"{prefix}{_yaml_float(value)}")
    elif isinstance(value, str):
        lines.append(f"{prefix}{_yaml_scalar(value)}")
    elif isinstance(value, dict):
        for k, v in value.items():
            lines.append(f"{prefix}{_yaml_scalar(str(k))}:")
            lines.extend(_dump_yaml_value(v, indent + 1))
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                lines.append(f"{prefix}-")
                for k, v in item.items():
                    lines.append(f"{prefix}  {_yaml_scalar(str(k))}:")
                    lines.extend(_dump_yaml_value(v, indent + 2))
            else:
                item_lines = _dump_yaml_value(item, 0)
                lines.append(f"{prefix}- {item_lines[0].lstrip()}")
    else:
        # Fallback to yaml.dump for complex types
        dumped = yaml.dump(value, default_flow_style=True).strip()
        lines.append(f"{prefix}{dumped}")

    return lines


def _add_yaml_comments(data: dict[str, Any], palette_name: str | None = None) -> str:  # ruff: ignore[complex-structure]  # existing; split when next changed
    """Generate YAML string with comments for a project dictionary."""
    lines: list[str] = []

    def add_section(comment: str, key: str, value: Any, indent: int = 0) -> None:
        prefix = "  " * indent
        yaml_key = _yaml_scalar(key)
        if comment:
            lines.append(f"{prefix}# {comment}")
        if isinstance(value, dict):
            if not value:
                lines.append(f"{prefix}{yaml_key}: {{}}")
            else:
                lines.append(f"{prefix}{yaml_key}:")
                for k, v in value.items():
                    add_section("", k, v, indent + 1)
        elif isinstance(value, list):
            if not value:
                lines.append(f"{prefix}{yaml_key}: []")
            else:
                lines.append(f"{prefix}{yaml_key}:")
                for item in value:
                    if isinstance(item, dict):
                        if not item:
                            lines.append(f"{prefix}  - {{}}")
                        else:
                            lines.append(f"{prefix}  -")
                            for k, v in item.items():
                                add_section("", k, v, indent + 2)
                    else:
                        dumped = _dump_yaml_value(item, 0)[0].lstrip()
                        lines.append(f"{prefix}  - {dumped}")
        else:
            dumped = _dump_yaml_value(value, 0)[0].lstrip()
            lines.append(f"{prefix}{yaml_key}: {dumped}")

    # Add header comment
    lines.extend(("# penpath project file", f"# version: {PROJECT_FILE_VERSION}", ""))

    # Version field
    add_section("Project file format version", "version", data.get("version", PROJECT_FILE_VERSION))

    # Metadata
    metadata = data.get("metadata", {})
    if metadata:
        lines.append("")
        add_section("Project metadata", "metadata", metadata)

    # Image
    image = data.get("image", {})
    if image:
        lines.append("")
        add_section("Input image configuration", "image", image)

    # Paper
    paper = data.get("paper", {})
    if paper:
        lines.append("")
        add_section("Paper configuration", "paper", paper)

    # Pen
    pen = data.get("pen", {})
    if pen:
        lines.append("")
        add_section("Pen configuration", "pen", pen)

    # Background pen (#255)
    background_pen = data.get("background_pen")
    if background_pen:
        lines.append("")
        add_section("Pen for the background region", "background_pen", background_pen)

    # Pens for colour regions
    colour_pens = data.get("colour_pens")
    if colour_pens:
        lines.append("")
        add_section("Pens for parts of the photo by colour", "colour_pens", colour_pens)

    # Region layers (#469)
    layers = data.get("layers")
    if layers:
        lines.append("")
        add_section("Parts of the photo drawn their own way (first wins)", "layers", layers)

    # Palette (a built-in name, or an explicit ordered pen list)
    if palette_name:
        lines.append("")
        add_section("Built-in palette (drawing order)", "palette", palette_name)
    elif data.get("pens"):
        lines.append("")
        add_section("Ordered pens (drawing order)", "pens", data["pens"])

    # Saved look preset
    style = data.get("style")
    if style:
        lines.append("")
        add_section("Saved look preset (sketch or outline)", "style", style)

    # PFM
    pfm = data.get("pfm", {})
    if pfm:
        lines.append("")
        add_section("Pen Follower Module (PFM) configuration", "pfm", pfm)

    # Text captions
    text_items = data.get("text")
    if text_items:
        lines.append("")
        add_section("Single-stroke text placed on the page", "text", text_items)

    # Decorative frame (#319)
    frame = data.get("frame")
    if frame:
        lines.append("")
        add_section("Frame round the picture", "frame", frame)

    # Output
    output_path = data.get("output_path")
    if output_path:
        lines.append("")
        add_section("Output SVG file path", "output_path", output_path)

    return "\n".join(lines)


def _resolve_palette_yaml(data: dict[str, Any]) -> dict[str, Any]:
    """Expand a YAML ``palette:`` name to pens and enforce pen exclusivity."""
    selected = [
        key
        for key in ("pen", "palette", "pens")
        if key in data and data[key] not in (None, "", [], {})
    ]
    if len(selected) > 1:
        raise ProjectLoadError(
            "Project sets mutually exclusive pen fields: "
            + ", ".join(selected)
            + ". Use only one of 'pen', 'palette' or 'pens'"
        )

    if not data.get("palette"):
        return data

    name = data["palette"]
    if not isinstance(name, str):
        raise ProjectLoadError("'palette' must be a built-in palette name")

    from penpath.presets.palettes import get_palette

    try:
        palette = get_palette(name)
    except ValueError as e:
        raise ProjectLoadError(f"Unknown palette: {name}") from e

    resolved = dict(data)
    resolved["pens"] = [pen.model_dump(mode="json") for pen in palette.pens]
    resolved["palette_name"] = palette.name
    del resolved["palette"]
    return resolved


def load_yaml(path: Path) -> Project:
    """Load and validate a project from a YAML file.

    Parameters
    ----------
    path : Path
        Path to the project YAML file.

    Returns
    -------
    Project
        Validated project model.

    Raises
    ------
    ProjectLoadError
        If the file cannot be read, parsed, or validated.
    """
    if not path.exists():
        raise ProjectLoadError(f"Project file not found: {path}")
    if not path.is_file():
        raise ProjectLoadError(f"Path is not a file: {path}")

    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ProjectLoadError(f"Failed to parse YAML: {e}") from e

    if data is None:
        raise ProjectLoadError("Project file is empty")

    if not isinstance(data, dict):
        raise ProjectLoadError("Project file must contain a YAML mapping")

    # Handle version migration
    version = data.get("version", 1)
    if version != PROJECT_FILE_VERSION:
        # Placeholder for future version migration logic
        data = _migrate_project(data)

    try:
        project = Project.model_validate(_resolve_palette_yaml(data))
    except ValidationError as e:
        raise ProjectLoadError(f"Project validation failed: {e}") from e

    return project


def save_yaml(project: Project, path: Path) -> None:
    """Save a project to a YAML file with comments.

    Parameters
    ----------
    project : Project
        Project model to save.
    path : Path
        Path to write the project YAML file.

    Raises
    ------
    ProjectSaveError
        If the file cannot be written.
    """
    # Ensure parent directory exists
    path.parent.mkdir(parents=True, exist_ok=True)

    # Dump to dict with version and metadata
    data = project.model_dump(mode="json")
    data["version"] = PROJECT_FILE_VERSION
    if data["image"].get("background") is None:
        del data["image"]["background"]
    if data.get("style") is None:
        del data["style"]

    # Add metadata if not present
    if "metadata" not in data:
        data["metadata"] = {
            "created": datetime.now(UTC).isoformat(),
            "modified": datetime.now(UTC).isoformat(),
            "version": package_version("penpath"),
        }

    try:
        yaml_str = _add_yaml_comments(data, project.palette_name)
        with path.open("w", encoding="utf-8") as f:
            f.write(yaml_str)
    except OSError as e:
        raise ProjectSaveError(f"Failed to write project file: {e}") from e


def _migrate_project(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate project data to the current version.

    Parameters
    ----------
    data : dict
        Project data dictionary.

    Returns
    -------
    dict
        Migrated project data dictionary.
    """
    # Placeholder for future version migrations
    # Each migration step should transform data from version N to N+1
    migrated = data.copy()
    migrated["version"] = PROJECT_FILE_VERSION
    return migrated


__all__ = [
    "PROJECT_FILE_VERSION",
    "ProjectLoadError",
    "ProjectSaveError",
    "load_yaml",
    "save_yaml",
]
