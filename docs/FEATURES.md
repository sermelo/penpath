# penpath Feature Proposal

**Status**: For board decision (MVP / planned / later / out)  
**Reference**: DrawingBotV3 v1.6.25-stable-free (read-only)  
**Goal**: Smallest CLI that turns a photo into a good, plottable SVG

---

## Feature Table

| # | Feature | User value | Settings | Source (DrawingBotV3) | Size | Dependencies | Decision |
|---|---------|------------|----------|----------------------|------|--------------|----------|
| **Input** |||||||
| 1 | Load raster image (PNG, JPG, TIFF, BMP) | Starting point for all workflows | Path, auto-orient (EXIF) | `files/loaders/ImageFileLoader.java` | S | Pillow / imageio | **MVP** |
| 2 | Load SVG as reference layer | Trace over existing vector art | Path, scale, opacity | `files/loaders/` (partial) | M | svgpathtools | **later** |
| 3 | Batch input directory | Process many images at once | Glob pattern, output dir template | New | S | stdlib | **later** |
| **Image Filters** |||||||
| 4 | Grayscale / luminance extraction | Convert to single channel for drawing | Method (luminance, lightness, average, R/G/B) | `image/PixelData*.java` | S | Pillow / OpenCV | **MVP** |
| 5 | Threshold / posterize | Reduce to N tones for multi-pen | Levels (2–256), dither (none, Floyd-Steinberg, ordered) | `image/filters/ThresholdFilter.java`, `PosterizeFilter` | S | Pillow / OpenCV | **MVP** |
| 6 | Blur (Gaussian, Box) | Remove noise, soften detail | Radius, sigma | `image/filters/GaussianFilter.java`, `BoxBlurFilter.java` | S | Pillow / OpenCV | **MVP** |
| 7 | Contrast / brightness / gamma | Adjust tonal range before drawing | Contrast, brightness, gamma | `image/filters/HSBAdjustFilter.java` (partial) | S | Pillow / OpenCV | **MVP** |
| 8 | Invert | Negative image for light-on-dark | — | `image/filters/InvertFilter.java` | XS | Pillow | **MVP** |
| 9 | Crop / resize / rotate | Frame and scale to paper | Box, target DPI, fit mode (contain/cover/stretch) | `image/format/ImageCropping.java` | S | Pillow | **MVP** |
| 10 | Edge detect (Canny, Sobel) | Extract contours for outline styles | Method, thresholds, sigma | `image/filters/*Edge*.java` | M | OpenCV | **later** |
| 11 | Stylize filters (oil, emboss, stamp, halftone) | Artistic pre-processing | Per-filter params | `image/filters/*` (STYLIZE category) | M | OpenCV / custom | **out** — not core to "photo → plottable SVG" |
| 41 | Background removal | Plot only the people or the main subject, not a busy background | Subject (`people` / `any`), fill colour, clean-up, no-download | New | S | onnxruntime (optional `ml` extra), NumPy, SciPy, Pillow | **done** — `penpath cutout` with U²-Net human / IS-Net (Apache-2.0, local, CPU); `convert` treats transparent pixels as paper |
| 12 | Filter pipeline / presets | Chain and save filter sequences | Ordered list, enable/disable per step | `image/ImageFilterSettings.java` | S | — | **later** |
| **Drawing Algorithms (PFMs)** |||||||
| 13 | Sketch Lines (hatching) | Versatile pen-and-ink look from photos | Line density, max fill, min/max length, angle range, shading on/off, squiggles, erasing, seed; no strokes across light areas (`white_threshold`, fixed level) or across areas lighter than the stroke's start (`bridge_contrast`, #205) | `pfm/PFMSketchLinesBasic.java` + settings in `Register.java` | L | NumPy, custom geometry | **MVP** |
| 14 | Sketch Squares (grid hatching) | Structured, graphic look | Grid angle, line density, min/max length, max fill, seed, stroke cap, `white_threshold`, `bridge_contrast` | `pfm/PFMSketchSquaresBasic.java` | M | NumPy | **implemented** — LUC-137 part 2 (registry, presets, CLI and project file), part 3 previews [coarse](images/sketch-squares/santa_coarse.png) / [fine](images/sketch-squares/santa_fine.png) / [crosshatch](images/sketch-squares/santa_crosshatch-grid.png) and [gate](TESTING.md#enforced-gates); built and merged. `sketch_squares:clean` (#204): crosshatch-grid with `white_threshold=0.5`, eyes and mouths drawn as islands with no lines across the skin |
| 15 | Spiral (sawtooth) | Continuous-line, single-pass plots | Spiral type (Archimedean/parabolic), centre, ring spacing, amplitude, velocity range, connected lines | `pfm/PFMSpiralBasic.java` | M | NumPy | **done** — LUC-138 ported the algorithm, registered `spiral_sawtooth` with presets and CLI support, and shipped the previews [default](images/spiral-sawtooth/santa_spiral_default.png), [fine](images/spiral-sawtooth/santa_spiral_fine.png), [bold](images/spiral-sawtooth/santa_spiral_bold.png), [parabolic](images/spiral-sawtooth/santa_spiral_parabolic.png) and the [gate](TESTING.md#enforced-gates); one continuous line is proven on the free Santa portrait |
| 16 | Contour tracing (potrace-style) | Clean vector outlines from thresholded image | Turn policy, turd size, alpha max, opticurve | New (DrawingBotV3 Premium only) | L | scikit-image, Shapely | **done** — registered `contour` PFM with presets and `-s` settings (LUC-144/145); no DrawingBotV3 code ported. Previews: [portrait](images/contour/contour_portrait.png), [silhouette](images/contour/contour_silhouette.png); [gate](TESTING.md#enforced-gates) |
| 17 | Stippling / pointillism | Dot-based shading | Dot density, min/max radius, jitter, seed, stroke cap | New | M | NumPy, Poisson disk | **MVP** — shipped in LUC-140; registered `stipple` PFM with three presets and `-s` settings (LUC-153/154). Previews: [default](images/stipple/stipple_default.png), [fine](images/stipple/stipple_fine.png), [bold](images/stipple/stipple_bold.png); [gate](TESTING.md#enforced-gates) |
| 18 | Multi-pen / colour separation | CMYK, RGB, or custom palette splits | Separation mode (CMYK, RGB, threshold layers), per-layer PFM | `drawing/ColorSeparationHandler.java` (Default only in free) | L | — | **MVP** — approved on 2026-11-24 for multi-colour plots; the default path stays simple: one pen gives one layer, exactly as before |
| **Pens & Colour** |||||||
| 19 | Hatch / cross-hatch (PFM) | Engraving-style straight and woven lines | Spacing (mm), band angles and darkness thresholds, min length/gap, variable spacing, serpentine, join runs, jitter, seed | New | M | NumPy, Shapely | **implemented** — LUC-167 part 1 ported the algorithm with explicit millimetre scale arguments, part 2 registered `hatch` with four presets and `-s` settings, part 3 added the opt-in `join_runs` setting; previews [face default](images/hatch/face_hatch_default.png) / [face crosshatch](images/hatch/face_hatch_crosshatch.png) / [photo default](images/hatch/photo_hatch_default.png) / [photo crosshatch](images/hatch/photo_hatch_crosshatch.png) / [gradient](images/hatch/gradient_hatch_default.png) / [sphere](images/hatch/sphere_hatch_default.png) and the [gate](TESTING.md#enforced-gates); all acceptance lines met, including 5x fewer pen lifts on `photo.jpg` |
| 34 | Patch hatch (PFM) | Hand-drawn pen-and-ink cross-hatching | Spacing (mm), patch size range, detail split, layer angles, thresholds (default from pen width), follow edges, angle and edge jitter, joining, seed | New | M | NumPy, Shapely, scikit-image | **implemented** — previews [Santa](images/patch-hatch/patch_hatch_plot.png) / [face](images/patch-hatch/face_patch_hatch.png) / [face close-up](images/patch-hatch/face_patch_hatch_detail.png) / [photo](images/patch-hatch/photo_patch_hatch.png) |
| 35 | TSP art (PFM) | One continuous line through weighted dots | Dot spacing (mm), tone gamma, min tone, max dots, relaxation iterations, 2-opt passes, closed, seed | New | M | NumPy, SciPy (KD-tree), Shapely | **implemented** (LUC-177) — previews [Santa](images/tsp/tsp_plot.png) / [face](images/tsp/face_tsp.png) / [photo](images/tsp/photo_tsp.png) |
| 36 | Squiggle rows (PFM) | Wavy rows, fast to plot | Row spacing (mm), angle, max amplitude, frequency range, tone gamma, min tone, skip white, serpentine | New | S | NumPy, Shapely | **implemented** (LUC-178) — previews [Santa](images/squiggle/squiggle_plot.png) / [face](images/squiggle/face_squiggle.png) / [photo](images/squiggle/photo_squiggle.png) |

| 37 | Engraving (PFM) | Copper-plate line-width tone | Line spacing (mm), layout (straight / swirl / contour), angle, swirl turns and centre, max width, tone gamma / min / blur, hairline, edge thresholds | New | M | NumPy, SciPy, scikit-image | **implemented** — previews [Santa straight](images/engraving/santa_default.png) / [swirl](images/engraving/santa_swirl.png) / [contour](images/engraving/santa_contour.png) / [face, all layouts](images/engraving/face_layouts.png) |
| 38 | Flow hatch (PFM) | Curved cross-hatching that follows the image's form | Spacing range (mm), family angles, min tone, tone gamma / blur, direction blur, fill reach, default angle, test ratio, step, max turn, min/max length, link ends (hidden connectors), seed | New | M | NumPy, scikit-image | **implemented** — previews [Santa](images/flow-hatch/flow_hatch_plot.png) / [face](images/flow-hatch/face_flow_hatch.png) / [photo](images/flow-hatch/photo_flow_hatch.png) |
| 39 | Property hatch (PFM) | Per-pixel hatching properties from tone and depth | Spacing range (mm), family angles, min tone, tone gamma / blur, depth map, depth boost, background tone, silhouette band width and strength, depth-slope direction, direction blur, fill reach, default angle, local stroke length range, test ratio, step, max turn, link ends, seed | New | M | NumPy, SciPy, Shapely, scikit-image | **implemented** — opt-in prototype; README example uses `property_hatch:depth` with `-s depth=PATH` |
| 42 | Pen and ink (PFM) | Engraving-style cross-hatching from the photo itself (replaces asking an image model for an engraving) | Share of the subject per hatch family, family angles and spacing (mm), line-end jitter, smallest patch (mm²), depth map and bulge (mm), depth / tone blur, min line length, internal grid (px/mm), skin mask (or `auto`, by colour) with skin share and smallest skin patch, feature lines (scale, threshold, hysteresis, end joining, min length, busy-texture filter), silhouette, seed | New | M | NumPy, SciPy, scikit-image, Shapely | **implemented** — presets `soft` and `bold` |
| 40 | Depth blend hatch (PFM) | Photo tone blended with inverted, contrast-stretched depth before hatching | Depth map, CLAHE clip limit, global contrast factor, geometric blend weight, engine (hatch / property hatch), style preset id, palette angle offset, seed | New | M | NumPy, Pillow, scikit-image, Shapely | **implemented** — opt-in prototype; README example uses `depth_blend_hatch:default` with `-s depth=PATH` |
| 20 | Pen library (width, colour, type) | Match physical pens | Width (mm), colour (hex/CMYK), type (ballpoint, fountain, brush, marker), opacity | `files/json/presets/PresetDrawingPen*.java` | S | — | **MVP** |
| 21 | Pen pressure / width variation | Expressive strokes | Min/max width, pressure curve | New (DrawingBotV3 has easing) | M | — | **later** |
| 22 | Virtual paper (size, margins, colour) | Preview composition | Paper size (A4, A3, custom), margins, background colour | `plotting/canvas/*.java` | S | — | **MVP** |
| **Line Optimisation** |||||||
| 23 | Line simplification (RDP) | Reduce points, keep shape | Tolerance (mm) | `geom/operation/GeometryOperationSimplify.java` | S | shapely / custom | **MVP** |
| 24 | Line sorting (TSP / nearest-neighbour) | Minimize pen-up travel | Algorithm (greedy, 2-opt, OR-Tools), start point | `geom/spatial/TSPSequencer*.java`, `STRTreeSequencer*.java` | M | OR-Tools / custom | **MVP** |
| 25 | Line merging / join collinear | Reduce segments | Angle tolerance, distance tolerance | `geom/operation/GeometryOperationOptimize.java` | S | shapely | **MVP** |
| 26 | vpype pipeline integration | Industry-standard optimization & export | vpype commands (linemerge, linesimplify, reloop, linesort, write) | `integrations/vpype/*.java` | M | vpype (Python) | **MVP** — use vpype CLI as backend |
| **Output** |||||||
| 27 | SVG export (layers per pen) | Standard vector format for plotters | Paper size, DPI, layer naming, inkscape:groupmode, background layer | `files/exporters/SVGExporter.java` | S | svgwrite / lxml | **MVP** |
| 28 | GCode export | Direct machine control | Pen up/down commands, feed rates, units, header/footer | `files/exporters/GCodeExporter.java` | M | — | **planned** — LUC-51 Phase 7 (machine profiles); built and merged |
| 29 | HPGL / DXF export | Legacy cutter support | — | New | M | — | **out** |
| 30 | PNG/PDF preview | Quick visual check | DPI, antialiasing, show pen-up moves | `files/exporters/ImageExporter.java`, `PDFExporter.java` | S | Cairo / reportlab | **later** |
| **Presets & Config** |||||||
| 31 | Project file (JSON/YAML) | Save/load full pipeline | All settings above | `files/json/projects/*.java` | M | pyyaml | **MVP** |
| 32 | Preset system (filters, PFM, pens, paper) | Reuse/share configurations | Name, description, tags | `files/json/presets/*.java` | M | — | **later** |
| 33 | CLI config file (TOML) | Persistent defaults | Default paper, pen, PFM, vpype path | New | XS | toml | **MVP** |

---

## PFM comparison contact sheet (LUC-141/160)

`penpath compare IMAGE -o sheet.png` draws one labelled tile per registered PFM
and preset on the same image, using the library functions
`penpath.core.render_contact_sheet()` and `penpath.presets.list_sheet_entries()`.
It is a PNG for choosing a look before plotting, not a step in the SVG → G-code
path. The [committed sheet](images/compare/contact_sheet.png) and the
[gate table](TESTING.md#enforced-gates)
show every look on the Santa portrait.

## Library-only outline pass (LUC-129, part 2 of 3)

`penpath.core.outline_strokes(image, OutlineSettings)` extracts contour strokes
from an image before tone is applied: it detects edges with the project's
scikit-image dependency, thins them to a one-pixel skeleton, chains the pixels
into polylines, simplifies them and drops specks. The result is a
`list[shapely.LineString]` in image pixel coordinates, deterministic for a given
image and settings, with every point inside the image bounds. Settings such as
`blur_sigma`, `edge_sigma`, `low_threshold`, `high_threshold`, `close_radius`,
`min_component_pixels`, `min_length` and `simplify_tolerance` are validated by
the `OutlineSettings` Pydantic model.

```python
from penpath.core import OutlineSettings, load_image, outline_strokes

image = load_image("photo.jpg")
strokes = outline_strokes(image, OutlineSettings())
```

`penpath convert --style outline` now runs this pass before a light Sketch Lines
tone pass. `penpath.core.get_style` and `draw_styled_lines` expose the same
saved looks to library callers; `--style sketch` and no style at all keep the
Sketch Lines defaults unchanged.

---

## Decision Rationale

### MVP (18 features) — "Photo → good, plottable SVG"
| # | Feature | Why MVP |
|---|---------|---------|
| 1 | Load raster image | Absolute prerequisite |
| 4 | Grayscale | Single-channel input for drawing algos |
| 5 | Threshold | Enables multi-tone → multi-pen later; also binary for contour |
| 6 | Blur | Essential denoising for photos |
| 7 | Contrast/brightness/gamma | Photos need tonal adjustment before drawing |
| 8 | Invert | Light-on-dark workflows |
| 9 | Crop/resize/rotate | Fit to paper, set DPI |
| 13 | Sketch Lines | Most versatile free PFM; handles shading, texture, artistic control |
| 18 | Multi-pen / colour separation | approved on 2026-11-24 for multi-colour plots; the default path stays simple: one pen gives one layer, exactly as before |
| 19 | Pen library | Physical pen matching is core to plotting |
| 21 | Virtual paper | Defines output bounds |
| 22 | Line simplification | Raw PFM output is dense; RDP makes it plottable |
| 23 | Line sorting | Unsorted lines = hours of pen-up travel |
| 24 | Line merging | Collinear segments waste time |
| 25 | vpype pipeline | Battle-tested optimization + SVG export; we wrap it, not reimplement |
| 26 | SVG export | Primary deliverable format |
| 30 | Project file | Reproducibility, handoff |
| 32 | CLI config | Sensible defaults without flags every run |

**MVP Scope**: Two PFMs (Sketch Lines and Contour), one pen by default and an ordered palette for multi-pen, vpype for optimization/export, minimal but complete filter chain for photo prep.

### Later (9 features) — "Polish and versatility"
- Sketch Squares, Spiral (additional styles)
- Edge detect (outline mode)
- Filter pipeline/presets, pen pressure, preview renders, preset system
- Batch input

### Out (6 features) — "Not core, niche, or premium-only in ref"
- Stylize filters (artistic, not "photo → plottable")
- Stippling (can be approximated with Sketch Lines)
- HPGL/DXF (legacy, low demand)
- Premium PFMs (not in free reference)
- Colour splitters beyond Default (Premium in DrawingBotV3)
- Video/transition filters (irrelevant for stills)

---

## Implementation Approach for MVP Features

| Feature | Build Strategy |
|---------|----------------|
| Load image | `Pillow.Image.open()` — standard, handles EXIF |
| Grayscale / Threshold / Blur / Contrast / Invert / Crop/resize | `Pillow.ImageOps` + `ImageFilter` + `ImageEnhance` — pure Python, zero native deps beyond Pillow |
| Sketch Lines | Port logic from `PFMSketchLinesBasic.java` → Python/NumPy. Core: random-angle line search, darkest-pixel sampling, shading branch, squiggle/erase helpers. ~300 LOC. |
| Pen library | Dataclass + JSON/YAML serialization. Built-in presets for common pens (0.3mm fineliner, 0.5mm rollerball, etc.) |
| Virtual paper | Dataclass (size, margins, bg). Used for coordinate scaling and SVG viewBox. |
| Line simplification | `shapely.simplify()` (RDP) — fast, robust, C-backed. |
| Line sorting | Greedy nearest-neighbour + 2-opt pass (pure Python, no OR-Tools dep). Good enough for MVP. |
| Line merging | `shapely.ops.linemerge()` + custom collinear join. |
| vpype pipeline | Shell out to `vpype` CLI (installed separately). Input: raw geometries → `linemerge linesimplify reloop linesort write`. Keeps penpath lightweight. |
| SVG export | `svgwrite` — generate `<g id="pen-...">` layers, inkscape:groupmode, viewBox from paper. |
| Project file | Pydantic model → YAML (human-readable, diffable). Round-trip safe. |
| CLI config | `tomllib` (stdlib 3.14+) / `tomli` fallback. `~/.config/penpath/config.toml`. |

---

## Dependency Summary (MVP)

| Runtime | Purpose | Install |
|---------|---------|---------|
| Python ≥3.14 | Core | — |
| Pillow | Image I/O, filters | `pip install pillow` |
| NumPy | Sketch Lines math | `pip install numpy` |
| shapely | Geometry ops (simplify, merge) | `pip install shapely` |
| svgwrite | SVG output | `pip install svgwrite` |
| pyyaml | Project files | `pip install pyyaml` |
| vpype (external) | Line optimization + final SVG | `pip install vpype` (user installs) |

**Total direct deps**: 5 pure-Python or manylinux wheels. No Rust, no C++ toolchain.

---

## Non-Goals (Explicit)

- GUI / preview window
- Real-time parameter tuning
- Plugin system (v1)
- Cloud / batch service
- Premium PFM parity (closed source)

---

## Next Steps

1. Board reviews and marks each row **MVP / later / out**
2. Architect writes `docs/PLAN.md`, `docs/CONVENTIONS.md`, `docs/TESTING.md`, `docs/CLI.md`
3. The maintainer creates tickets from the plan
4. Build starts with shared core (image I/O, geometry, CLI scaffold)