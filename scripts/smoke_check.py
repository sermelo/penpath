#!/usr/bin/env python3
"""Check the smoke-test outputs are byte-identical to the Linux reference.

The Windows and macOS CI jobs run ``penpath convert`` and ``penpath gcode`` on
a fixture image, then this script asserts the SVG and G-code bytes match the
hashes produced on Linux, proving the output is byte-identical across OSes.

To regenerate ``EXPECTED`` after an intentional default-output change, run from
the repository root and paste the printed hashes below:

    uv run penpath convert tests/fixtures/images/reference/circle.png \\
        -o smoke.svg -s seed=42 --max-resolution 128
    uv run penpath gcode smoke.svg --profile generic -o smoke.gcode
    sha256sum smoke.svg smoke.gcode
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

EXPECTED = {
    "smoke.svg": "081581eb0632ebed1207ece66eac88edcfbea8070a9031b4b4b8ff94d19ad936",
    "smoke.gcode": "2b2b88546afe90bc85324d5efd04c1ff7b98b1c518479721b93d4dd820962f50",
}


def main() -> int:
    failed = False
    for name, want in EXPECTED.items():
        got = hashlib.sha256(Path(name).read_bytes()).hexdigest()
        if got != want:
            print(f"{name}: sha256 {got} != expected {want}", file=sys.stderr)
            failed = True
    if failed:
        return 1
    print("smoke output bytes match the Linux reference")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
