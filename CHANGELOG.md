# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **`contour` rebuilt** (#230): clean outlines from the `pen_and_ink` line code instead of grey-level iso-lines, which came out jagged and full of small blobs. It draws feature lines (XDoG with hysteresis, traced, joined and smoothed), the smoothed edges of big dark areas, and the subject's silhouette on a white or cut-out background; segments under 0.5 mm are thinned out. New settings: `lines`, `line_scale`, `line_threshold`, `line_weak`, `line_join`, `line_min`, `busy`, `shape_levels`, `shape_blur`, `shape_min`, `silhouette`, `grid`. **Breaking:** `threshold`, `levels`, `turn_policy`, `turd_size`, `alpha_max`, `opticurve`, `smoothing` and `simplify_tolerance` are gone; using one stops with a message naming the replacement. The `portrait` and `silhouette` presets are kept with new values. `contour_strokes` now takes `pixels_per_mm` and `pen_width_mm` like the other scaled PFMs.
- `--palette` now mixes colours like printed inks (#231): each colour is drawn with the best mix of at most two colour pens plus black, and each pen's layer is its ink coverage, so hatching from several pens overlaps and blends. Photos keep their colours (bright petals, dark green leaves) instead of splitting into pale flat areas with the wrong pen. `--palette-split nearest` (project `image.palette_split`) restores the one-pen-per-pixel split. `info palette-match` takes `--palette-split` and reports `split`; with `mix` its rows can add up to more than 100 %. Library: `separate_palette(..., method=)`, `mix_coverage`.
- penpath now runs on Python 3.11, 3.12 and 3.13 as well as 3.14 (`requires-python = ">=3.11"`, was `>=3.14`), so it installs on the Python most Linux distributions ship (#236). CI runs the unit tests on every supported version and the integration tests on 3.11 too.

### Fixed

- With one pen, `channel_mix` and `grayscale:method=...` at the start of `-f` now see the colour photo. Before, a single-pen drawing was split to plain luminance before the filters ran, so these colour-to-grey steps had no effect (#238). Drawings without them are unchanged.
- CI and the PyPI publish job no longer install Ubuntu image libraries with apt: Pillow and the other dependencies install as wheels, and the step failed on some `ubuntu-latest` runner images (#232).

### Added

- `regions` PFM (#240): each part of the picture drawn with its own line direction and treatment, like a hand-inked drawing where walls follow their courses and windows are hatched across them. The colour photo (`colour=auto`, resolved by convert) is split into parts (Felzenszwalb) and neighbouring parts of similar colour are grouped into elements. Each part is hatched along its strongest edge direction, or its element's, or at an angle unlike its neighbours'; look-alike neighbours are turned 45 degrees apart. Small dark parts are filled solid, very light ones stay paper and busy texture with no direction is scribbled. Density inside a part still follows the photo's tone (four hatch levels), and feature lines are drawn on top. Settings: `colour`, `part_size`, `segment_scale`, `merge`, `direction`, `spacing`, `levels`, `solid`, `solid_area`, `blank`, `busy`, `scribble`, `lines`, `line_threshold`, `line_min`, `seed`. Works on buildings and pictures with clear parts; soft photos are better with `flow_hatch`.
- `denoise` filter (#270): removes photo noise and grain before drawing (non-local means), as strongly as the noise measured in the photo, so clean photos stay nearly unchanged; colour noise in CIE Lab is filtered harder (`strength`, `chroma`). On grainy test photos `pen_and_ink` drew about half the short stray marks, as clean as with the SCUNet model tried in #249, in 1 - 4 s and with no model. Library: `denoise`, `estimate_noise`.
- `--background-pen PEN` and `--subject-outline` (project `background_pen`, `image.subject_outline`): the background region drawn with a second pen in its own layer (e.g. grey behind a black subject; one pen only), and the subject's smoothed silhouette drawn with the main pen (#255). With `--background-density` the density applies to the background pen's width.
- `--background-pfm PFM[:PRESET]` and `--background-gap MM` (project `image.background_pfm`, `image.background_gap`): the background as its own region, in another style (e.g. `stipple` behind a `flow_hatch` subject, default settings or a preset) and/or with a blank band of paper round the subject (#255). With `--background-density`, the density applies to the background style. `--background-gap` works on its own.
- `penpath upscale` and `convert --upscale[=always]` (project `image.upscale: auto|always`, optional `ml` extra): enlarge a small or JPEG-damaged photo 4x before drawing, with Real-ESRGAN's `realesr-general-x4v3` (BSD-3-Clause, 5 MB, about 2 s for a 300 px photo on 4 cores), so thumbnails draw without blur or stray marks from JPEG blocks (#249). `auto` only upscales photos smaller than the working resolution; the drawing keeps its size on paper. The ONNX file is penpath's conversion of the published weights, hosted on the `models-v1` release and SHA-256 pinned. Library: `penpath.core.image.upscale`.
- `edge_sketch` setting `busy` (0 - 1, default 0): fewer dashes on busy texture such as feathers, fur and foliage, by weighting edges with how consistent their direction is (structure-tensor coherence); outlines stay (#262).
- `channel_mix:filter=auto` and `strength` (#238): weights picked from the photo so that colours that differ stay different in grey (contrast-preserving decolourisation); `strength` blends any mix with plain luminance. Library: `auto_mix_weights`.
- `guided` filter (#238): edge-preserving smoothing with the guided filter (`radius`, `eps`); calm walls and sky before hatching. `pen_and_ink` and `contour` share its code (`penpath.core.image.smooth`).
- Tone filters (#238): `levels` (black/white points and gamma), `curve` (S-curve or flatter), `channel_mix` (colour to grey with channel weights or a named B&W filter: `red`, `orange`, `yellow`, `green`, `blue`) and `shadows_highlights` (open up dark regions, recover light ones, detail kept). `curve` changes drawings most.
- `laser_grbl` machine profile and `docs/LASER.md` (part of #252): GRBL laser-mode G-code for a diode laser engraver. The beam is off (`M5`) for every travel and on with `M4 S<power>` for every line; each SVG layer (pen) gets its own power from its colour (`laser.power_pct: [lightest, darkest]`, black burns at the darkest) or by name (`laser.pens`, with an optional own speed), so a palette becomes several greys in one job with no pauses and no Z moves. Profiles gain an optional `laser` section with placeholders `{power}`, `{power_pct}` and `{s_max}`; impossible powers, Z heights in a laser profile and a `down_code` without `{power}` are rejected with the key named. `docs/LASER.md` covers importing penpath SVGs into LightBurn, LaserGRBL and xTool Creative Space, styles that suit a laser, overburn and laser safety. Untested on real hardware. Library: `GcodeLayer.color`, `LaserProfile`, `LaserPen`, `pen_darkness`.
- `--background-density` (project `image.background_density`): draw the background with fewer lines while keeping its tones, so the subject stands out (#255). The background is drawn as if the pen were `1 / density` times wider and each part is clipped at the subject's edge; the subject comes from `--background-subject any|people|PATH` (cut-out model or a mask file). `hatch`, `patch_hatch` and `flow_hatch`. Owl in `flow_hatch` at 0.5: 133 m to 82 m of line.
- `edge_sketch` PFM: a quick notebook sketch (#242). Short, nearly straight strokes grow both ways along the strongest edges (gradient magnitude times local darkness), bend a little with the edge, and stop where the edge fades, where they reach an earlier stroke, or after `max_bend` degrees; short strokes are dropped and drawing stops when the strongest edge left is weaker than `stop_ratio` of the first. Ported from img2plot (MIT). Settings: `min_length`, `max_length`, `line_spacing` (mm), `max_bend` (degrees), `stop_ratio`, `continue_ratio`, `blur` (mm), `local_contrast`, `seed`.
- `relief` PFM: draws the subject's 3D shape instead of its darkness (#240). Parallel lines are raised by a depth map (near = up) and hidden wherever a line in front of them rose higher (floating-horizon hidden-line removal), like a terrain or ridgeline plot: long strokes and few pen lifts. The depth comes from `depth=auto` (the `ml` extra's model, run during convert) or a file; without one the darkness is the height. The depth is cleaned and boosted before drawing: thin near structures such as whiskers are removed (`thin`), the subject's depth range is stretched to the full height with a flat background (`stretch`), small forms such as eyes and folds are boosted by adding back the depth minus its blur, computed inside the subject only (`detail`, `detail_size`), and the step at the silhouette is spread so lines climb it as slopes instead of vertical walls (`edge`). Other settings: `spacing`, `height`, `angle`, `smooth`, `background`, `min_length`, `seed`.
- `kernel` filter: convolution kernels before drawing (#238). Named kernels (`sharpen`, `unsharp`, `motion_blur`, `emboss`, and edge kernels `laplacian`, `log`, `dog`, `sobel`, `prewitt`, `scharr`) or your own matrix (`-f "kernel:matrix=0 -1 0;-1 5 -1;0 -1 0"`, up to 9x9). Edge kernels darken the image along edges or give the edge map alone (`keep_image=false`); `mix` blends. `kernel:name=unsharp,sigma=2,mix=1.5` gives finer lines with `contour` and `pen_and_ink`. `info filters` now also describes `depth_fade`, `kuwahara` and `soft_background`.
- `soft_background` filter: keep the background but blur and lighten it, so the subject stands out like in a photo with a shallow depth of field (#233). The subject comes from a mask (`mask=PATH`, or `mask=people` / `mask=any` to make it with the cut-out model during convert, cached) or a depth map (`depth=PATH|auto`). Settings: `strength` (default 0.5), `blur` (default 3 px), `contrast` (default 1; lower flattens the background towards its average tone), `floor` (default 0; a lowest background darkness so a high strength makes it sparser but never blank). Library: `penpath.core.image.cutout.load_mask` and `auto_mask_path`.
- `triangles` PFM: the picture as a triangle mesh. Dots are placed with density following darkness (the same weighted Voronoi stippling as `tsp`, plus a minimum density for light areas and dots along the border), joined by a Delaunay triangulation, and every edge is drawn, chained into long strokes. Settings: `point_spacing`, `tone_gamma`, `min_density`, `max_points`, `relax_iterations`, `border`, `seed`.

## [0.2.0] - 2026-12-10

Portraits without an online image model, and fewer, better styles. Background removal (`penpath cutout`, `--remove-background`) and the new `pen_and_ink` engraving style run locally; styles, presets and settings that gave weak or duplicate results are removed (see Removed: some ids from 0.1.0 now stop with a message naming the replacement).

### Added

- `penpath cutout` (optional `ml` extra): remove a photo's background with a small local model, keeping the people (U²-Net human segmentation) or any main subject (`--subject any`, IS-Net), both Apache-2.0 and run on the CPU. Writes a transparent PNG, or fills the background with `--background white`. Library: `penpath.core.image.cutout.subject_mask` and `apply_mask`.
- `penpath convert --remove-background[=any]`: remove the background and draw in one step (project files: `remove_background: people|any` in the image section).
- `pen_and_ink` PFM (preset `bold`): engraving-style cross-hatching made from the photo itself. Each hatch family covers a share of the subject's darkest pixels, so light skin stays paper on any exposure; a white or cut-out background stays paper and the subject gets an outline; with `-s depth=auto` the lines bow over the subject's forms; `soft` staggers line ends so tones blend. Works on an internal grid of at least 8 px/mm whatever the working resolution.
- `pen_and_ink` faces: feature lines (eyes, mouths, folds) as whole strokes (XDoG with hysteresis, traced and joined), and `-s skin=auto`, which finds skin by colour without a model (`penpath.core.image.skin`) so each face is ranked against itself and only its shadow side is hatched; greyer hair is split off the skin. `-s busy=0.25` drops short marks in busy textures.

### Removed

- **Breaking:** the `engraving`, `property_hatch` and `depth_blend_hatch` PFMs. `engraving`'s straight layout was a weaker `hatch` and its swirl and contour layouts gave unreadable blobs; `property_hatch` drew the same as `flow_hatch`; `depth_blend_hatch`'s default drew the same as `property_hatch`. Use `pen_and_ink` (also with `-s depth=auto`) or `flow_hatch`.
- **Breaking:** presets that looked like the default, filled the white background or failed: every `sketch_lines` preset except `default` (the bare names `fine`, `bold`, `shaded`, `squiggly`, `crosshatch`, `hatch_horizontal`, `hatch_vertical` too), `sketch_squares:coarse`/`:fine`, all `spiral_sawtooth`, `hatch`, `patch_hatch` and `squiggle` presets, `flow_hatch:default`/`:fine`/`:bold`/`:light`/`:dense`, `tsp:default`, `pen_and_ink:soft` (now the default) and `stipple_default`/`stipple_bold`. A removed id stops with a message naming what to use; the defaults and `-s` settings replace them (for example `-s spiral_type=parabolic`, `-s angle=45` for diagonal squiggles, `-s join_lines=true` for fast patch hatch).
- **Breaking:** the `--style hatch` look (a Sketch Lines bundle that duplicated presets); `sketch` and `outline` remain.
- Settings that changed nothing: `squiggle` `serpentine` (rows always alternate) and `flow_hatch` `min_tone` (the pen width always overrode it).

### Changed

- `spiral_sawtooth` defaults are the old `fine` preset (`ring_spacing=5`, `amplitude=0.8`, velocity 40 - 100): the old default rings were too coarse to read a photo.
- Docs: a shorter README with a gallery of different photos (owl, cat, cathedral, astronaut, sunflower, lake) instead of Santa for every style, a "which style for which photo" table, and a "remove the background first" section with before/after examples (people, an animal, a flower in colour) in place of the image-model engraving step. The per-style examples and commands moved to the new `docs/GALLERY.md`; the example photos' licences are in `docs/images/sources/README.md`. The README's paper table listed presets that do not exist (`a4_landscape`, `postcard`, ...); it now links the real list in `docs/CLI.md`.

### Fixed

- `penpath cutout`: the models' masks are made at 320 or 1024 px and were blurry and a few pixels off the real edge, so a drawing of the cut-out showed the outline twice (at the mask's edge and at the real one). The edge is now snapped to the photo's own edges with a colour guided filter (`--no-refine` keeps the old edge; library: `refine_edges`).
- `penpath convert` printed "SVG saved to" but wrote no file when nothing was drawn (a blank or very light image); it now writes a blank page of the paper's size, after the "No lines generated" warning. `Drawing.to_svg` does the same.
- `penpath convert` drew transparent parts of an image as if they were their (often black) hidden colour; transparent pixels are now blank paper.
- The project-file examples in the README and `docs/CLI.md` used keys the loader does not read; they now match the real format, and a test loads every one.

## [0.1.0] - 2026-12-09

First release on PyPI.

### Added

- `penpath convert`: photo to plot-ready SVG with thirteen pen follower modules (`sketch_lines`, `sketch_squares`, `contour`, `stipple`, `spiral_sawtooth`, `hatch`, `patch_hatch`, `tsp`, `squiggle`, `engraving`, `flow_hatch`, `property_hatch`, `depth_blend_hatch`) and their presets, image filters, saved looks, pen and paper presets, multi-pen palettes with one SVG layer per pen, YAML project files and seeded, reproducible output.
- `penpath preview`, `compare` and `evaluate`: simulated plot images, a contact sheet of every PFM and preset, and likeness, tone and machine-cost scores.
- `penpath gcode`: SVG to G-code for converted 3D printers and pen plotters, with machine profiles for a Z-axis or servo/solenoid pen lift, page placement, pen-change pauses and an optional frame to check the paper position. Built-in templates `marlin_pen` (any Marlin printer with a pen holder), `servo`, `generic` and the tested `aquila`; `penpath info profile NAME --as NEW_NAME` copies one to edit, and [docs/MACHINES.md](docs/MACHINES.md) explains the setup.
- `penpath depth` (optional `ml` extra): depth maps for `depth_fade` and depth-aware hatching.
- `penpath info` and `penpath config`.
- `sketch_squares:clean` preset: `crosshatch-grid` with `white_threshold=0.5`, so strokes stop at light areas such as skin instead of drawing lines across them to reach isolated dark parts (eyes, mouths). The `white_threshold` help now says it controls this.
- `bridge_contrast` setting for `sketch_lines` and `sketch_squares`: a stroke stops before areas more than that much lighter than the pixel it started on, so it no longer draws lines across lighter skin or mid grey to reach isolated dark parts (eyes, mouths). Off by default (1.0); 0.25 - 0.4 suits portraits.

### Changed

- Declare the package licence as GPL-3.0-or-later so the published metadata matches the GPLv3 text in [LICENSE](LICENSE).

[Unreleased]: https://github.com/sermelo/penpath/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/sermelo/penpath/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sermelo/penpath/releases/tag/v0.1.0
