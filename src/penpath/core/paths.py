"""Per-platform user config and cache directories for penpath.

The XDG environment variables are honoured first on every OS, then
``platformdirs`` picks the platform's own location, so the same code works on
Linux, macOS and Windows without changing Linux behaviour.
"""

from __future__ import annotations

import os
from pathlib import Path

import platformdirs

APP_NAME = "penpath"


def config_dir() -> Path:
    r"""Directory that holds penpath's user config files.

    ``$XDG_CONFIG_HOME/penpath`` when that variable is set, otherwise the
    platform's per-user config directory (``~/.config/penpath`` on Linux,
    ``~/Library/Application Support/penpath`` on macOS,
    ``%LOCALAPPDATA%\penpath`` on Windows).
    """
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / APP_NAME
    return Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))


def cache_dir() -> Path:
    r"""Directory that holds penpath's cache (downloaded models, depth maps).

    ``$PENPATH_CACHE_DIR`` when set, else ``$XDG_CACHE_HOME/penpath`` when
    set, else the platform's per-user cache directory (``~/.cache/penpath``
    on Linux, ``~/Library/Caches/penpath`` on macOS,
    ``%LOCALAPPDATA%\penpath\Cache`` on Windows).
    """
    explicit = os.environ.get("PENPATH_CACHE_DIR")
    if explicit:
        return Path(explicit)
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / APP_NAME
    return Path(platformdirs.user_cache_dir(APP_NAME, appauthor=False))


__all__ = ["APP_NAME", "cache_dir", "config_dir"]
