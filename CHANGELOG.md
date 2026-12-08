# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `sketch_squares:clean` preset: `crosshatch-grid` with `white_threshold=0.5`, so strokes stop at light areas such as skin instead of drawing lines across them to reach isolated dark parts (eyes, mouths). The `white_threshold` help now says it controls this.

### Changed

- Declare the package licence as GPL-3.0-or-later so the published metadata matches the GPLv3 text in [LICENSE](LICENSE).
