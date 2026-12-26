# penpath Feature Proposal

**Status**: For board decision (MVP / planned / later / out)  
**Goal**: Smallest CLI that turns a photo into a good, plottable SVG

---

## Feature Table

| # | Feature | User value | Settings | Size | Dependencies | Decision |
|---|---------|------------|----------|------|--------------|----------|
| **Input** ||||||
| 1 | Load raster image (PNG, JPG, TIFF, BMP) | Starting point for all workflows | Path, auto-orient (EXIF) | S | Pillow / imageio | **MVP** |
| 2 | Load SVG as reference layer | Trace over existing vector art | Path, scale, opacity | M | svgpathtools | **later** |
| 3 | Batch input directory | Process many images at once | Glob pattern, output dir template | S | stdlib | **later** |
| **Image Filters** ||||||
| 4 | Grayscale / luminance extraction | Convert to single channel for drawing | Method (luminance, lightness, average, R/G/B) | S | Pillow / OpenCV | **MVP** |
| 5 | Threshold / posterize | Reduce to N tones for multi-pen | Levels (2–256), dither (none, Floyd-Steinberg, ordered) | S | Pillow / OpenCV | **MVP** |
| 6 | Blur (Gaussian, Box) | Remove noise, soften detail | Radius, sigma | S | Pillow / OpenCV | **MVP** |
| 7 | Contrast / brightness / gamma | Adjust tonal range before drawing | Contrast, brightness, gamma | S | Pillow / OpenCV | **MVP** |
| 8 | Invert | Negative image for light-on-dark | — | XS | Pillow | **MVP** |
| 9 | Crop / resize / rotate | Frame and scale to paper | Box, target DPI, fit mode (contain/cover/stretch) | S | Pillow | **MVP** |
| 10 | Edge detect (Canny, Sobel) | Extract contours for outline styles | Method, thresholds, sigma | M | OpenCV | **later** |
| 11 | Stylize filters (oil, emboss, stamp, halftone) | Artistic pre-processing | Per-filter params | M | OpenCV / custom | **out** — not core to "photo → plottable SVG" |
| 41 | Background removal | Plot only the people or the main subject, not a busy background | Subject (`people` / `any`), fill colour, clean-up, no-download | S | onnxruntime (optional `ml` extra), NumPy, SciPy, Pillow | **done** — `penpath cutout` with U²-Net human / IS-Net (Apache-2.0, local, CPU); `convert` treats transparent pixels as paper; `--point` / `--exclude` / `--box` keep the object you point at (MobileSAM, #246) |
| 48 | Upscale small photos | Draw thumbnails and JPEG-damaged photos without blur or stray marks | Auto (only when smaller than the working resolution) or always, no-download | S | onnxruntime (optional `ml` extra), NumPy, Pillow | **done** — `penpath upscale`, `convert --upscale` with Real-ESRGAN general x4 v3 (BSD-3, 5 MB, local, CPU) (#249) |
| 49 | Denoise | Remove grain from dim or high-ISO photos so it does not become stray marks | Strength (relative to the measured noise), chroma factor | S | scikit-image, SciPy | **done** — `denoise` filter, non-local means with Immerkaer noise estimate (#270) |
| 44 | Soft background | Keep the scene but blur and lighten it, like a shallow depth of field | Subject mask (`people` / `any` / file) or depth map, strength, blur | S | NumPy, SciPy (onnxruntime for `people` / `any`) | **done** — `soft_background` filter (#233) |
| 47 | Background region | Draw the background with fewer lines, in another style, or with a blank band round the subject | Subject mask (`any` / `people` / file), density, background style (PFM or preset), gap (mm) | S | NumPy, SciPy, Shapely (onnxruntime for `any` / `people`) | **done** — `--background-density`, `--background-pfm`, `--background-gap` (#255) |
| 63 | Region layers | Draw each part of the photo its own way: leaves scribbled, trunk in flowing lines, sky left as paper | Layers in order, each with masks (files or `people` / `any`), a style with settings, density, a pen, or blank | S | NumPy, Shapely (onnxruntime for `people` / `any`) | **done** — `layers:` in a project file; `penpath parts` suggests the parts by object or colour and takes your own regions; *Choose parts...* in the GUI groups them and gives each a style and a pen, with a brush, a rectangle, and clicks or boxes round objects to make and correct parts; *Group alike* and *Suggest styles* (`penpath parts --advise`) propose both (#469). |
| 50 | Vignette (leave detail out) | Finish a drawing the way a hand does: fewer, sparser marks towards the edges, the bottom, or away from the subject (unfinished lower floor, quiet corners) | Mode (`edges` / `bottom` / `subject`), strength, inner/outer (where the fade starts / is full), power, floor; subject from mask or depth map | S | NumPy, SciPy (onnxruntime for `people` / `any` mask) | **done** — `vignette` filter (#280); a distance ramp, unlike the abrupt `soft_background` mask split and `depth_fade`; previews [cathedral](images/gallery/vignette_cathedral_bottom.png) / [portrait](images/gallery/vignette_portrait_edges.png); [gate](TESTING.md#enforced-gates) |
| 51 | Shade by the 3D form | Faces and objects look round even in a flatly lit photo: the side of each form turned away from a light gets denser lines | Depth map (`auto` or file), strength, light azimuth / elevation, relief height, smoothing, largest form size, background on/off | S | NumPy, SciPy (onnxruntime for `auto`) | **done** — `shade` filter (#281): Lambert shading of the depth surface relative to a flat one, added to the photo's darkness; previews [astronaut](images/gallery/shade_flow_hatch_astronaut.png) / [cat](images/gallery/shade_flow_hatch_cat.png) |
| 53 | Tone and kernel filters | Shape the tones before drawing like in a photo editor: black/white points, curves, B&W colour filters, open shadows, sharpen | Levels (black, white, gamma), curve, channel mix (weights, named filter or `auto`), shadows/highlights, convolution kernels (named or own matrix), guided smoothing | S | NumPy, SciPy | **done** — `levels`, `curve`, `channel_mix`, `shadows_highlights`, `kernel`, `guided` filters (#238) |
| 54 | Hue shift between pens | Colours that fall between two palette pens (olive needles between brown and green) reach the pen you mean | Source hue (`auto` or degrees), target (degrees or `pen:NAME`), window width, chroma boost, min chroma, skin protection, mask | S | NumPy, SciPy | **done** — `hue` filter (#313) |
| 55 | Erase objects | Paint out a passer-by, a sign or a lamp post before drawing | Points / box / mask, grow | S | onnxruntime (optional `ml` extra), NumPy, Pillow | **done** — `penpath erase` with LaMa (Apache-2.0, local, CPU, #250) |
| 56 | Faces in every style | Faces stay light and readable whatever the style, with eyes and mouths as fine lines | Skin (`auto` by colour or a mask), share of each patch kept, smallest patch, edge ramp, feature lines on/off | S | NumPy, SciPy, scikit-image | **done** — `--skin` (#304); `pen_and_ink -s skin=auto` since 0.2.0 |
| 57 | Lights and catchlights | Fairy lights, bokeh and catchlights drawn as clean marks, not hatched over | Mark (`star` / `ring` / `none`), size, max count, radius range, contrast, catchlights | S | NumPy, SciPy | **done** — `--points` (#305); preview [bokeh](images/gallery/lights_bokeh_after.png) |
| 12 | Filter pipeline / presets | Chain and save filter sequences | Ordered list, enable/disable per step | S | — | **later** |
| **Drawing Algorithms (PFMs)** ||||||
| 13 | Sketch Lines (hatching) | Versatile pen-and-ink look from photos | Line density, max fill, min/max length, angle range, shading on/off, squiggles, erasing, seed; no strokes across light areas (`white_threshold`, fixed level) or across areas lighter than the stroke's start (`bridge_contrast`, #205) | L | NumPy, custom geometry | **MVP** |
| 14 | Sketch Squares (grid hatching) | Structured, graphic look | Grid angle, line density, min/max length, max fill, seed, stroke cap, `white_threshold`, `bridge_contrast` | M | NumPy | **implemented** — LUC-137 part 2 (registry, presets, CLI and project file), part 3 previews [coarse](images/sketch-squares/santa_coarse.png) / [fine](images/sketch-squares/santa_fine.png) / [crosshatch](images/sketch-squares/santa_crosshatch-grid.png) and [gate](TESTING.md#enforced-gates); built and merged. `sketch_squares:clean` (#204): crosshatch-grid with `white_threshold=0.5`, eyes and mouths drawn as islands with no lines across the skin |
| 15 | Spiral (sawtooth) | Continuous-line, single-pass plots | Spiral type (Archimedean/parabolic), centre, ring spacing, amplitude, velocity range, connected lines | M | NumPy | **done** — LUC-138 ported the algorithm, registered `spiral_sawtooth` with presets and CLI support, and shipped the previews [default](images/spiral-sawtooth/santa_spiral_default.png), [fine](images/spiral-sawtooth/santa_spiral_fine.png), [bold](images/spiral-sawtooth/santa_spiral_bold.png), [parabolic](images/spiral-sawtooth/santa_spiral_parabolic.png) and the [gate](TESTING.md#enforced-gates); one continuous line is proven on the free Santa portrait |
| 16 | Contour (outlines only) | Clean vector outlines: feature lines, shape edges, silhouette | Line scale / threshold / hysteresis / join / min length, busy, shape levels / blur / min area, silhouette, depth contours (depth map, levels, min gap) | L | scikit-image, SciPy, Shapely | **done** — rebuilt in 0.3.0 on the `pen_and_ink` feature-line code (#230, [before/after](images/contour/contour_before_after.png)); the potrace-style iso-line tracer (LUC-144/145) is gone. Previews: [portrait](images/contour/contour_portrait.png), [silhouette](images/contour/contour_silhouette.png), [depth contours](images/gallery/contour_depth_cat.png) (#281); [gate](TESTING.md#enforced-gates) |
| 17 | Stippling / pointillism | Dot-based shading | Dot density, min/max radius, jitter, seed, stroke cap | M | NumPy, Poisson disk | **MVP** — shipped in LUC-140; registered `stipple` PFM with the `fine` preset and `-s` settings (LUC-153/154; `default` and `bold` removed in 0.2.0). Previews: [default](images/stipple/stipple_default.png), [fine](images/stipple/stipple_fine.png); [gate](TESTING.md#enforced-gates) |
| 18 | Multi-pen / colour separation | CMYK, RGB, or custom palette splits | Separation mode (CMYK, RGB, threshold layers), per-layer PFM | L | — | **MVP** — approved on 2026-11-24 for multi-colour plots; the default path stays simple: one pen gives one layer, exactly as before; **done** — `--palette` mixes up to two colour pens plus black per colour (`--palette-split mix`, #231), portraits keep skin light (#306); `--colour-pen` draws one colour region of a one-pen drawing with a second pen (#315) |
| **Pens & Colour** ||||||
| 19 | Hatch / cross-hatch (PFM) | Engraving-style straight and woven lines | Spacing (mm), band angles and darkness thresholds, min length/gap, variable spacing, serpentine, join runs, jitter, seed | M | NumPy, Shapely | **implemented** — LUC-167 part 1 ported the algorithm with explicit millimetre scale arguments, part 2 registered `hatch` with four presets and `-s` settings, part 3 added the opt-in `join_runs` setting; previews [face default](images/hatch/face_hatch_default.png) / [face crosshatch](images/hatch/face_hatch_crosshatch.png) / [photo crosshatch](images/hatch/photo_hatch_crosshatch.png) / [gradient](images/hatch/gradient_hatch_default.png) / [sphere](images/hatch/sphere_hatch_default.png) and the [gate](TESTING.md#enforced-gates); all acceptance lines met, including 5x fewer pen lifts on `photo.jpg` |
| 34 | Patch hatch (PFM) | Hand-drawn pen-and-ink cross-hatching | Spacing (mm), patch size range, detail split, layer angles, thresholds (default from pen width), follow edges, angle and edge jitter, joining, seed | M | NumPy, Shapely, scikit-image | **implemented** — previews [Santa](images/patch-hatch/patch_hatch_plot.png) / [face](images/patch-hatch/face_patch_hatch.png) / [face close-up](images/patch-hatch/face_patch_hatch_detail.png) / [photo](images/patch-hatch/photo_patch_hatch.png) |
| 35 | TSP art (PFM) | One continuous line through weighted dots | Dot spacing (mm), tone gamma, min tone, max dots, relaxation iterations, 2-opt passes, closed, seed | M | NumPy, SciPy (KD-tree), Shapely | **implemented** (LUC-177) — previews [Santa](images/tsp/tsp_plot.png) / [face](images/tsp/face_tsp.png) / [photo](images/tsp/photo_tsp.png) |
| 36 | Squiggle rows (PFM) | Wavy rows, fast to plot | Row spacing (mm), angle, max amplitude, frequency range, tone gamma, min tone, skip white, serpentine | S | NumPy, Shapely | **implemented** (LUC-178) — previews [Santa](images/squiggle/squiggle_plot.png) / [face](images/squiggle/face_squiggle.png) / [photo](images/squiggle/photo_squiggle.png) |

| 37 | Engraving (PFM) | Copper-plate line-width tone | — | M | — | **removed** in 0.2.0: its straight layout looked like a weaker `hatch` and its swirl / contour layouts gave unreadable blobs; `pen_and_ink` (42) is the engraving look. See DECISIONS 2026-12-10. |
| 38 | Flow hatch (PFM) | Curved cross-hatching that follows the image's form | Spacing range (mm), family angles, min tone, tone gamma / blur, direction blur, fill reach, default angle, test ratio, step, max turn, min/max length, link ends (hidden connectors), seed | M | NumPy, scikit-image | **implemented** — previews [Santa](images/flow-hatch/flow_hatch_plot.png) / [face](images/flow-hatch/face_flow_hatch.png) / [photo](images/flow-hatch/photo_flow_hatch.png) |
| 39 | Property hatch (PFM) | Per-pixel hatching properties from tone and depth | — | M | — | **removed** in 0.2.0: looked the same as `flow_hatch` with 25 settings more. See DECISIONS 2026-12-10. |
| 42 | Pen and ink (PFM) | Engraving-style cross-hatching from the photo itself | Share of the subject per hatch family, family angles and spacing (mm), line-end jitter, smallest patch (mm²), depth map and bulge (mm), depth / tone blur, min line length, internal grid (px/mm), skin mask (or `auto`, by colour) with skin share and smallest skin patch, feature lines (scale, threshold, hysteresis, end joining, min length, busy-texture filter), silhouette, seed | M | NumPy, SciPy, scikit-image, Shapely | **implemented** — presets `soft` and `bold` |
| 43 | Triangles (PFM) | Triangle mesh over darkness-weighted dots: small triangles shade dark, large ones light | Dot spacing (mm), tone gamma, min density, max dots, relaxation iterations, border, seed | M | NumPy, SciPy (Delaunay), Shapely | **implemented** (#229) — [astronaut](images/gallery/triangles_astronaut.png) / [owl cut-out](images/gallery/cutout_triangles_owl.png) |
| 45 | Edge sketch (PFM) | Quick notebook sketch: short, nearly straight strokes grown along edges, more of them where it's dark (after img2plot, MIT) | Min / max stroke length (mm), line spacing (mm), max bend (deg), stop ratio, continue ratio, blur (mm), local contrast (CLAHE), seed | M | NumPy, SciPy, scikit-image, Shapely | **implemented** (#242) — [cat](images/gallery/edge_sketch_cat.png) / [cathedral](images/gallery/edge_sketch_cathedral.png) |
| 46 | Relief (PFM) | The subject's 3D shape: parallel lines raised by a depth map, hidden lines removed (ridgeline / terrain plot) | Depth map (`auto` or file), line spacing and height (mm), angle, thin-structure removal, subject stretch, detail boost and its size, silhouette edge width, smoothing, background on/off, min length, feature lines on the surface (threshold, min length, busy) | M | NumPy, SciPy, Shapely; depth model from the `ml` extra | **implemented** (#240; feature lines #281) — [owl](images/gallery/relief_owl.png) / [cat](images/gallery/relief_cat.png) / [cat with lines](images/gallery/relief_lines_cat.png) |
| 52 | Regions (PFM) | Each part of the picture with its own line direction and treatment: parts by colour (Felzenszwalb) grouped into elements, hatched along each part's edges or at an angle unlike its neighbours', small dark parts solid, busy texture scribbled, tone per pixel, feature lines on top; calm (low-edge) areas share one direction and hatch phase so soft photos stay calm (#277); with a depth map, surfaces at different depths are different elements (#281); windows found as grids of bars along their length (in an element or a group enclosed by its wall, grown over glass of their colour), light bars left as paper, dark ones drawn, panes hatched across them, outline drawn as a solid frame band; dark windows found at a brightness-discounted contrast and growth stopped past the outermost bars (#302); large flat parts keep a near-horizontal peak below `direction` as stone courses (#276); parts of one kind handed to another PFM (`treatments`, #279) or chosen from their texture (`auto_style`: fur `flow_hatch`, grain `stipple`, #296); with `--palette` each pen's hatch is turned so colours mix | Colour photo (`auto` or file), depth map (`auto` or file) with its weight and merge gap, part size (mm²), segment scale, merge distance, direction strength, smooth (calm-area edge threshold, 0 off), spacing (mm), four hatch levels, solid tone and area, blank tone, busy, scribble on/off, feature lines and their threshold and min length, thin bars (widest bar, contrast), frames on/off, frame width, treatments per kind, automatic style from texture, seed | L | NumPy, SciPy, scikit-image, Shapely | **implemented** (#240, calm areas #277, depth #281, window bars #278, courses #276, treatments #279, texture styles #296) — [cathedral](images/gallery/regions_cathedral.png) / [owl](images/gallery/regions_owl.png) / [cat with depth](images/gallery/regions_depth_cat.png) |
| 62 | Wavefront (PFM) | Lines that sweep over the page from an edge or a point, crowd together in the dark and bend round the subject; few pen lifts | Start (edge or point), line spacing in light and dark areas (mm), tone gamma, smoothing (mm), min length, skip white | M | NumPy, scikit-image, Shapely | **implemented** (#461) — [Santa](images/gallery/wavefront_santa.png) / [cat from a point](images/gallery/wavefront_cat_point.png); [gate](TESTING.md#enforced-gates) |
| 40 | Depth blend hatch (PFM) | Photo tone blended with inverted, contrast-stretched depth before hatching | — | M | — | **removed** in 0.2.0: its default drew the same as `property_hatch`; `pen_and_ink -s depth=auto` and the `depth_fade` filter cover depth. See DECISIONS 2026-12-10. |
| 20 | Pen library (width, colour, type) | Match physical pens | Width (mm), colour (hex/CMYK), type (ballpoint, fountain, brush, marker), opacity | S | — | **MVP** |
| 21 | Pen pressure / width variation | Expressive strokes | Min/max width, pressure curve | M | — | **later** |
| 22 | Virtual paper (size, margins, colour) | Preview composition | Paper size (A4, A3, custom), margins, background colour | S | — | **MVP** |
| **Line Optimisation** ||||||
| 23 | Line simplification (RDP) | Reduce points, keep shape | Tolerance (mm) | S | shapely / custom | **MVP** |
| 24 | Line sorting (TSP / nearest-neighbour) | Minimize pen-up travel | Algorithm (greedy, 2-opt, OR-Tools), start point | M | OR-Tools / custom | **MVP** |
| 25 | Line merging / join collinear | Reduce segments | Angle tolerance, distance tolerance | S | shapely | **MVP** |
| 26 | vpype pipeline integration | Industry-standard optimization & export | vpype commands (linemerge, linesimplify, reloop, linesort, write) | M | vpype (Python) | **MVP** — use vpype CLI as backend |
| **Output** ||||||
| 27 | SVG export (layers per pen) | Standard vector format for plotters | Paper size, DPI, layer naming, inkscape:groupmode, background layer | S | svgwrite / lxml | **MVP** |
| 28 | GCode export | Direct machine control | Pen up/down commands, feed rates, units, header/footer | M | — | **done** — `penpath gcode --profile` with built-in profiles (`generic`, `marlin_pen`, `servo`, `aquila`, `laser_grbl`, `vplotter`) and user profiles, made by answering questions with `penpath machine new` and checked with `penpath machine test`; see [MACHINES](MACHINES.md) and [LASER](LASER.md) |
| 58 | Single-stroke text | A caption or a name plotted cleanly with the drawing | Text, Hershey font (19), size (mm), anchor or position, pen; per-line styles in a project file | S | — (fonts bundled) | **done** — `penpath text`, `convert --text`, project `text:` (#307) |
| 61 | Decorative frames | Finish a drawing like a card or a framed print | Style (9), lines, gap, size, margin, padding, round the picture or the page, pen | S | — | **done** — `convert --frame`, project `frame:` (#319); GUI step #332 |
| 29 | HPGL / DXF export | Legacy cutter support | — | M | — | **out** |
| 30 | PNG/PDF preview | Quick visual check | DPI, antialiasing, show pen-up moves | S | Cairo / reportlab | **later** |
| **Presets & Config** ||||||
| 31 | Project file (JSON/YAML) | Save/load full pipeline | All settings above | M | pyyaml | **MVP** |
| 32 | Preset system (filters, PFM, pens, paper) | Reuse/share configurations | Name, description, tags | M | — | **later** |
| 33 | CLI config file (TOML) | Persistent defaults | Default paper, pen, PFM, vpype path | XS | toml | **MVP** |
| 59 | Desktop app | Go from photo to plot without the command line: try styles and settings side by side, go back to any step, export the one you like | Session tree (steps, branches, undo, replay), Inspector over every setting, style gallery, variants, compare, image editors (crop, cut out, erase), export SVG / G-code / project | L | PySide6 (optional `gui` extra) | **done** (preview in 0.4.0) — `penpath gui`, `penpath session` (#237); guide: [GUI.md](GUI.md); hands-on Windows/macOS check #353, downloadable apps #354 |
| 60 | AI skill | An AI agent goes from a photo to a checked drawing without rediscovering penpath | Agent Skills folder: workflow, style and fix tables, photo preparation, colour, machine safety; its commands run in the tests | S | — | **done** — [`skills/penpath/`](../skills/penpath/SKILL.md) (#403); MCP server decision #404 |
| 61 | Suggestions | Know where to start with a photo | Measures the photo, then written rules pick five styles with settings and preparation; optional sheet of previews | S | cut-out models (optional `ml` extra) | **done** — `penpath suggest` and *Suggest styles* in the GUI (#254) |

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
- Colour splitters beyond the default nearest-colour split
- Video/transition filters (irrelevant for stills)

---

## Implementation Approach for MVP Features

| Feature | Build Strategy |
|---------|----------------|
| Load image | `Pillow.Image.open()` — standard, handles EXIF |
| Grayscale / Threshold / Blur / Contrast / Invert / Crop/resize | `Pillow.ImageOps` + `ImageFilter` + `ImageEnhance` — pure Python, zero native deps beyond Pillow |
| Sketch Lines | Python/NumPy. Core: random-angle line search, darkest-pixel sampling, shading branch, squiggle/erase helpers. ~300 LOC. |
| Pen library | Dataclass + JSON/YAML serialization. Built-in presets for common pens (0.3mm fineliner, 0.5mm rollerball, etc.) |
| Virtual paper | Dataclass (size, margins, bg). Used for coordinate scaling and SVG viewBox. |
| Line simplification | `shapely.simplify()` (RDP) — fast, robust, C-backed. |
| Line sorting | Greedy nearest-neighbour + 2-opt pass (pure Python, no OR-Tools dep). Good enough for MVP. |
| Line merging | `shapely.ops.linemerge()` + custom collinear join. |
| vpype pipeline | Shell out to `vpype` CLI (installed separately). Input: raw geometries → `linemerge linesimplify reloop linesort write`. Keeps penpath lightweight. |
| SVG export | `svgwrite` — generate `<g id="pen-...">` layers, inkscape:groupmode, viewBox from paper. |
| Project file | Pydantic model → YAML (human-readable, diffable). Round-trip safe. |
| CLI config | `tomllib` (stdlib 3.11+). `config.toml` in the platform config folder (`platformdirs`; `XDG_CONFIG_HOME` overrides it). |

---

## Dependency Summary (MVP)

| Runtime | Purpose | Install |
|---------|---------|---------|
| Python ≥3.11 | Core | — |
| Pillow | Image I/O, filters | `pip install pillow` |
| NumPy | Sketch Lines math | `pip install numpy` |
| shapely | Geometry ops (simplify, merge) | `pip install shapely` |
| svgwrite | SVG output | `pip install svgwrite` |
| pyyaml | Project files | `pip install pyyaml` |
| vpype (external) | Line optimization + final SVG | `pip install vpype` (user installs) |

**Total direct deps**: 5 pure-Python or manylinux wheels. No Rust, no C++ toolchain.

---

## Non-Goals (Explicit)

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