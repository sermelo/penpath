# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Machine profiles can lift the pen with commands instead of Z moves: set `pen.up_code` and `pen.down_code` (for example a servo's `M3 S30` / `M3 S90`) and leave out the Z heights. `penpath gcode` writes them for every pen up and down, and `penpath preview` follows them. The fields existed but were ignored before.
- Built-in machine templates `marlin_pen` (any Marlin 3D printer with a pen holder) and `servo` (servo or solenoid lift), next to `generic` and the tested `aquila`.
- `penpath info profile NAME --as NEW_NAME` prints a profile, comments included, to copy into your profiles file.
- `docs/MACHINES.md`: how to set up your own machine.

### Added

- `sketch_squares:clean` preset: `crosshatch-grid` with `white_threshold=0.5`, so strokes stop at light areas such as skin instead of drawing lines across them to reach isolated dark parts (eyes, mouths). The `white_threshold` help now says it controls this.
- `bridge_contrast` setting for `sketch_lines` and `sketch_squares`: a stroke stops before areas more than that much lighter than the pixel it started on, so it no longer draws lines across lighter skin or mid grey to reach isolated dark parts (eyes, mouths). Off by default (1.0); 0.25 - 0.4 suits portraits.

### Changed

- Declare the package licence as GPL-3.0-or-later so the published metadata matches the GPLv3 text in [LICENSE](LICENSE).
