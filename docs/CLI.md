# penpath CLI Reference (MVP)

**Command**: `penpath`  
**Config File**: `config.toml` in penpath's config folder (`~/.config/penpath/config.toml` on Linux; see [Environment Variables](#environment-variables))  
**Project File**: `project.yaml` (or `.penpath.yaml`)

---

## Global Options

| Option | Short | Env Var | Description |
|--------|-------|---------|-------------|
| `--config PATH` | `-c` | — | Config file path (default: the platform config folder's `config.toml`, e.g. `~/.config/penpath/config.toml` on Linux or `%LOCALAPPDATA%\penpath\config.toml` on Windows) |
| `--project PATH` | `-p` | — | Project file (YAML) — loads all settings |
| `--verbose` | `-v` | — | Increase log level (repeat: `-vv`, `-vvv`) |
| `--quiet` | `-q` | — | Suppress non-error output |
| `--no-color` | — | `NO_COLOR` | Disable colored output (standard) |
| `--version` | `-V` | — | Show version and exit |
| `--help` | `-h` | — | Show help for command |

**Priority**: CLI flags > Project file > Config file > Defaults

**Note**: Config files live in the platform config folder: `$XDG_CONFIG_HOME/penpath/config.toml` or `~/.config/penpath/config.toml` on Linux, `$XDG_CONFIG_HOME/penpath/config.toml` or `~/Library/Application Support/penpath/config.toml` on macOS, and `%XDG_CONFIG_HOME%\penpath\config.toml` or `%LOCALAPPDATA%\penpath\config.toml` on Windows. `penpath config path` prints the path in use. `--quiet` is currently implemented on `penpath convert`; see its Reporting Options below.

---

## Commands

### `penpath convert` — Photo → SVG (Main Command)

Convert a raster image to a plottable SVG using a Pen Follower Module (PFM).
`sketch_lines` is the default; run `penpath info pfms` to list every registered
PFM, its settings and its presets.

```bash
penpath convert [OPTIONS] INPUT_PATH [OUTPUT_PATH]
```

#### Arguments

| Argument | Description |
|----------|-------------|
| `INPUT_PATH` | Path to input image (PNG, JPG, TIFF, BMP). Transparent pixels count as blank paper, so a cut-out from `penpath cutout` draws only the subject |
| `OUTPUT_PATH` | Output SVG path (optional; default: `<input>_plot.svg` beside input). Equivalent to `-o/--output`. |

#### Image Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--filter NAME` | `-f` | — | Apply filter (repeatable: `-f grayscale -f threshold`). See **Filters** below. |
| `--background-density FLOAT` | — | `1.0` | In (0.2, 1]: draw the background with fewer lines, e.g. `0.5` about half as many, tones kept (the background is drawn as if the pen were `1 / density` times wider, and each part is clipped at the subject's edge). Only `hatch`, `patch_hatch` and `flow_hatch`. Project file: `image.background_density`. |
| `--background-subject any\|people\|PATH` | — | `any` | Where the subject is for `--background-density`, `--background-pfm`, `--background-gap`, `--background-pen` and `--subject-outline`: found with the cut-out model (`ml` extra, cached) or a mask file (transparency, or white = subject). Project file: `image.background_subject`. |
| `--background-pfm PFM[:PRESET]` | — | — | Draw the background in another style, with its default settings or a preset (e.g. `stipple`, `flow_hatch:single`); the subject keeps the main style. With `--background-density`, the density applies to this style |
| `--background-gap MM` | — | `0` | Leave this many mm of paper blank between the subject and the background (0 - 20) |
| `--background-pen PEN` | — | — | Draw the background with this pen (preset or `WIDTH[,COLOR]`) as its own layer, e.g. a lighter colour so the subject stands out; a pen change between the layers. With `--background-density` the density applies to this pen's width. One pen only (not with `--palette`). Project file: `background_pen` |
| `--colour-pen PEN[@KEY=VALUE,...]` | — | — | Draw the part of the photo near this pen's colour with this pen, as its own layer: e.g. `--pen 0.4,#1E3A8A --colour-pen 0.4,#E4002B` draws red hats in red and the rest in blue. The picture is drawn as usual and the strokes inside the colour region move to this pen, so the style and tones don't change. Repeatable (the first match wins); one main pen only (not with `--palette`); works with `--background-pen` (the colour region wins there too). The region is found in CIE Lab: hue within `width` degrees of the pen's colour (or `hue=DEGREES`; needed for a grey pen), chroma at least `min_chroma` and saturation at least `min_saturation`, skin left out, cleaned into solid patches and patches under `min_area` mm² dropped. Options after `@`: `hue`, `width` (default 25), `min_chroma` (25: coloured, not dark hair or pale walls), `min_saturation` (0.75: Lab C / sqrt(C² + L²), deep colours dark or bright, e.g. a dark red suit), `min_area` (20), `protect=skin\|none` (`skin`), `mask=PATH` (a mask file, white = region, instead of the colour match, e.g. from `penpath cutout --point`). Prints each region's share of the picture. Project file: `colour_pens` (list of `pen` plus the same options; `protect=none` is `protect_skin: false`). |
| `--points KEY=VALUE,...` | — | off | Draw small bright points (fairy lights, bokeh, catchlights) as clean paper discs with marks. Options: `mark=none\|ring\|star` (default `star`), `size=MM` clean-disc radius and mark scale (default 1.5), `max=INT` (default 80), `min_radius=MM` (0.5), `max_radius=MM` (2.0), `contrast=0..1` (0.35), `catchlights=true\|false` (default true: skin highlights larger than `catchlight_radius=MM` (1.0) are dropped, smaller ones stay clean paper with no mark). Points must be darker on all sides (7 of 8 directions) and are ranked by contrast x size; `max` keeps the strongest first. With `--palette`, marks use the pen closest to the light colour. Project file: `image.points`. |
| `--skin auto\|PATH\|off` | — | off | Keep skin light and readable in every tone style: find skin by colour (`auto`) or read a mask (white = skin). Each skin patch ranks its tones and keeps only its darkest `--skin-share` visible to the style; smaller patches than `--skin-island` are left alone. With `--palette`, the palette separation's own skin rule handles faces instead of applying the lift to every pen; see `--skin-ramp` for single-pen edges. Project file: `image.skin`. |
| `--skin-share FLOAT` | — | `0.15` | Share of each skin patch's darkest pixels that stays visible, 0 - 1. Project file: `image.skin_share`. |
| `--skin-island MM2` | — | `25` | Smallest skin patch treated, in square millimetres. Project file: `image.skin_island`. |
| `--skin-ramp MM` | — | `1.5` | Tone ramp width at the skin mask edge in millimetres (0 = hard cut-out). Project file: `image.skin_ramp`. |
| `--skin-lines` / `--no-skin-lines` | — | on | Draw eyes, mouths and folds as fine feature lines on top for hatch, patch_hatch, flow_hatch and regions (single pen). Project file: `image.skin_lines`. |
| `--subject-outline` | — | off | Draw the subject's smoothed silhouette (from `--background-subject`) with the main pen; outlines under 10 mm are left out. Project file: `image.subject_outline` |
| `--upscale[=always]` | — | off | Enlarge the photo 4x with a local model first (optional `ml` extra, same model as `penpath upscale`), only when it is smaller than the working resolution; `=always` every time (photos up to 2 MP). The drawing keeps its size on paper. Project file: `image.upscale: auto\|always`. |
| `--remove-background[=any]` | — | off | Remove the photo's background with a local model before drawing (optional `ml` extra, same models as `penpath cutout`): the people by default, `=any` for any main subject. The background becomes blank paper. |
| `--no-auto-orient` | — | `false` | Skip EXIF rotation and keep the stored pixel orientation and size (same as `auto_orient: false` in a project file) |
| `--auto-equalize` / `--no-auto-equalize` | — | `true` | Normalize the working image's luminance range (linear auto levels) once before drawing. Use `--no-auto-equalize` to keep the original tones. |
| `--max-coverage` | FLOAT (0, 1] | `0.8` | Largest share of the paper ink may cover where the image is black, measured with the pen width (stroke length × pen width). Lighter tones scale down in proportion. Algorithms with a regular line structure (Hatch, Patch Hatch, Flow Hatch, Squiggle, Spiral) are calibrated on a black 30 mm test patch first (a tiny picture on large paper is calibrated at 16 px per 30 mm, so it stays fast); then every algorithm's latest strokes are removed wherever ~3 mm windows still exceed the cap. Styles that step in whole layers or strokes land on the step at or just below the cap. `1` turns it off. Project file: `image.max_coverage`. |
| `--auto-levels-clip` | FLOAT 0–10 | `0` | Percent of pixels ignored at each end when auto equalize measures the tonal range. `0` uses the darkest and lightest pixel (a single speck or highlight can block the stretch); `0.5` stretches flat photos that have a few extreme pixels. Project file: `image.auto_levels_clip`. |
| `--tone-feedback` | INT 0–3 | `0` | Correction passes: draw, rasterise the strokes with the pen width, compare the blurred ink with the image's blurred tone, and draw again with a corrected tone curve (one curve for the whole image that only rises, so a gradient keeps its order). It starts from the `--max-coverage` calibrated image but aims at the image's real tone, so mid tones are not lightened along with black (the cap is still enforced). `1` is usually enough. Truer tone for Hatch, Flow Hatch, Patch Hatch, Engraving and Squiggle; not for Sketch Lines / Sketch Squares (worse on photos). Uses more ink (about +20-90 % line length) and costs one extra draw per pass. Project file: `image.tone_feedback`. |
| `--equalize-levels` / `--no-equalize-levels` | — | `false` | Equalise each pen's image onto the drawing algorithm's own tone steps just before drawing, so every step gets about the same share of the inked pixels: Hatch's bands, Patch Hatch's layers (from pen width and spacing), Engraving's stroke counts, Contour's levels, or 8 even steps for continuous algorithms. Makes dark and flat photos readable; it deliberately changes the tones, so SSIM against the original usually drops. Project file: `image.equalize_levels`. |
| `--background` / `--no-background` | — | mode-dependent | Mask paper-coloured pixels as no ink. On by default with `--palette`, off for a single pen; the flag overrides either mode. |
| `--background-threshold FLOAT` | — | `10` | Maximum CIE Lab distance from the detected paper colour treated as no ink. Giving it enables masking unless `--no-background` is also given. |
| `--background-method [global\|local]` | — | `local` | How paper is found: a smooth per-pixel field that follows lighting gradients and shadows, or one detected colour. Giving it enables masking unless `--no-background` is also given. |
| `--saturation FLOAT` | — | `1.0` | CIE Lab chroma multiplier for palette mode, in [0, 3]. `1.0` is off; `0` makes the image neutral. |
| `--palette-adapt` | — | `false` | Pick the multiplier automatically from the image and the palette. An explicit `--saturation` wins. |
| `--max-resolution PX` | — | derived | Longest side of the working image in pixels. Overrides the derived value (no clamp) and never enlarges. |
| `--no-downscale` | — | `false` | Keep the source pixels; do not downscale before drawing |

Auto equalization is on by default: before separation penpath stretches the
working image's luminance range `[lo, hi]` to `[0, 255]` with one linear lookup
table on every colour channel, leaving alpha untouched. Pass
`--no-auto-equalize` (or `image.auto_equalize: false`) to keep original tones.
It is one global pre-separation step, not a `-f` filter, so every palette pen
uses the same normalization.

Background masking follows auto equalization, before separation. `local`
(default) builds a smooth per-pixel paper field that follows lighting
gradients; `global` tests against one detected colour. The cut-off is in CIE
Lab ΔE: lowering it leaves paper noise unmasked, raising it eats faint ink.
Giving `--background-method` or `--background-threshold` enables masking
unless `--no-background` wins (default on with `--palette`, off for one pen).
The paper colour, method and masked percentage go to stderr; `--quiet`
silences them.

A colour boost follows masking, before separation. `--saturation FLOAT`
multiplies CIE Lab a* and b* in [0, 3] (`1.0` is a no-op, `0` is neutral);
`--palette-adapt` picks the factor from the image and palette, and an explicit
`--saturation` wins. Both need `--palette`; a single pen ignores them. The
factor used goes to stderr, e.g. `Saturation factor: 3.00 (palette-adapted)`,
unless `--quiet`.

#### Drawing Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--pfm NAME` | — | `sketch_lines` | Registered PFM, legacy preset or qualified `PFM:PRESET` id (see **PFM Presets** below). Run `penpath info pfms` to list them. |
| `--pfm-setting KEY=VALUE` | `-s` | — | Setting of the selected PFM (repeatable). See **PFM Settings** below. |
| `--style [sketch\|outline]` | — | — | Saved look: chooses the Sketch Lines settings, and the outline pass for `outline`. See **Saved Looks** below. |
| `--pen SPEC` | — | `fine` | Pen preset name or inline `WIDTH[,COLOR[,TYPE]]` (see **Pens** below) |
| `--palette NAME\|LIST` | — | — | Built-in palette name (`stabilo_88`) or inline `name=width,#hex;name2=width,#hex`. Mutually exclusive with `--pen`. |
| `--palette-split mix\|nearest` | — | `mix` | How `--palette` splits colours: `mix` blends up to two colour pens plus black per colour, `nearest` gives each pixel one pen. |
| `--key-layer` / `--no-key-layer` | — | mode-dependent | Trace a final black layer of edge strokes. On with `--palette`, off for a single pen; the flag overrides either mode. In palette mode with detected skin the key layer uses the smooth XDoG feature-line tracer so face outlines follow eyes and mouths. Palettes keep skin mostly paper with at most a light warm pen (Lab lightness >= 65) in shadows; without such a pen skin stays paper. |
| `--outline-method` | `canny`, `fdog` | `canny` | Edge detector for the key layer and `--style outline`. `fdog` (flow-based Difference of Gaussians, Kang et al. 2007) follows the image's edge flow and finds more connected inner lines (eyes, glasses, seams) on portraits; on busy landscapes Canny keeps long horizons better. [Comparison](images/outline/outline_methods.png) |
| `--paper NAME` | — | `a4` | Paper preset name or `WIDTHxHEIGHT[,MARGINS]` (e.g., `a4`, `210x297,10`, `190x190,20,5,20,5`) |
| `--margin MM` | — | paper value | Override the paper margin for one run: one value or four in top,right,bottom,left order |
| `--fit [fit\|fill\|none]` | — | `fit` | Image placement on the paper: contain, cover and crop, or use the `--dpi` pixel size |

#### Paper Fit and Margins

`--fit` chooses how the source image is placed in the drawable area (the paper
inset by its margins):

| Mode | Result |
|------|--------|
| `fit` (default) | Contain the whole image in the drawable area, keeping its aspect ratio and centred; one dimension touches the area edge. |
| `fill` | Cover the drawable area, keeping the aspect ratio, and crop the ink that falls outside it. |
| `none` | Draw at the image's pixel size at `--dpi`, centred on the paper; the drawing can run off the page. |

`--dpi` therefore sets the drawn size **only** with `--fit none`: `fit` and
`fill` scale the image to the paper and ignore the DPI for sizing. `--dpi`
defaults to 300.

`--margin MM` replaces the paper's margins for that run, including when
`--project` supplies the paper. Give one non-negative millimetre value for all
four sides, or four comma-separated values in **top,right,bottom,left** order.
`--paper WIDTHxHEIGHT[,MARGINS]` takes the same one-or-four margin form, with
the same order. A negative, non-finite or wrongly counted margin is a usage
error (exit 2) naming the option; a margin that leaves no drawable area is
rejected with a message suggesting a smaller margin or a larger paper.

In a project file the same controls are `paper.margin_mm` (a scalar or a
four-item list) and `paper.fit`; `--margin` and `--fit` override them for one
run. See [Project File Format](#project-file-format-projectyaml).

#### Saved Looks (`--style`)

`--style` picks one of two saved looks, so a recognisable drawing needs no
tuning. Any other value exits 2 and lists the valid names. Leaving the flag out
keeps the part 1 defaults exactly: the same settings, the same outline-free
pipeline and the same SVG.

| Style | Look |
|-------|------|
| `sketch` | The shipped part 1 default: tone-adaptive lines with visible tone steps. |
| `outline` | The deterministic edge pass first, then a light tone pass; shapes stay readable with minimal ink. |

Precedence, from strongest to weakest:

1. `-s KEY=VALUE` overrides any single value, whichever look or PFM supplied it.
2. An explicit non-default `--pfm NAME` (or the `pfm:` settings saved in a
   project file) supplies the PFM settings.
3. `--style NAME` (or `style:` in a project file) supplies the look's settings.
   `--pfm default` is *not* a non-default PFM, so the style still applies.
4. The built-in defaults apply when nothing else is given.

The look still decides the outline pass even if a non-default `--pfm` supplies
the tone settings: `--style outline --pfm hatch` draws hatch lines plus
edge strokes. With `--project`, adding only `-s` overrides the file's saved
settings; adding `--style` or `--pfm` replaces them from that look or preset.
`--style` also overrides the file's `style:` field for that run. The library
counterparts are `penpath.core.get_style`, `list_styles` and
`draw_styled_lines`.

#### Pens (`--pen`)

A preset name is looked up first (user config, then the built-ins listed under
**Pen Presets**). Otherwise `--pen` takes the inline form
`WIDTH[,COLOR[,TYPE]]`:

```bash
penpath convert photo.jpg --pen 0.4                       # black rollerball
penpath convert photo.jpg --pen 0.4,#FF6600               # named or #RRGGBB colour
penpath convert photo.jpg --pen 0.4,#000000,fineliner     # explicit type
```

`WIDTH` is in millimetres, greater than 0 and at most 10. Omitted `COLOR`
defaults to `#000000`; omitted `TYPE` defaults to `rollerball`. The accepted
types are `ballpoint`, `fineliner`, `fountain`, `brush`, `marker`, `rollerball`
and `gel`. Pydantic validates every field: an invalid width, colour or type
exits 2 with a message naming the field and what it accepts. `--pen 0.4` is
supported; there is no `default` alias.

#### Working Resolution

Large photos are downscaled before drawing. The working resolution is the
longest side of the image the drawing algorithm works on:

```
working_px = paper_longest_side_mm / pen_width_mm
```

The derived value is clamped to **256–1024 px**; the source is never enlarged
and keeps its aspect ratio. Pixel-valued Sketch Lines settings (`min_length`,
`max_length`, `sample_step`) are interpreted in working-image pixels and are not
scaled. A smaller page derives a smaller working resolution and recomposes the
image; to reproduce a reviewed drawing at another paper size, fix
`--max-resolution PX` and keep the settings so only the export scales — e.g.
`--max-resolution 475 --pen "0.4,#000000,fineliner"` maps 190x107 mm strokes
onto a 130x73 mm page. `--max-resolution` replaces the derived value without
clamping (never enlarging); `--no-downscale` draws at source resolution. The
chosen resolution goes to stderr, silenced by `--quiet`:

```
Working resolution: 475x358 px (source 4080x3072 px, scale 0.116)
```

`penpath info image` shows the planned resolution using the config defaults.

`--palette NAME|LIST` splits the loaded colour image before filtering.
`--palette-split mix` (the default) mixes colours like printed inks: for each
colour penpath finds the best mix of at most two colour pens plus black and
how much of each (per-channel absorbance, least squares; mixes ranked by CIE
Lab distance with hue weighted double, plus a small ink cost; colour pens far
from the colour's hue cost more, and so does a colour pen with only a thin
share, under 30 %, which would be lost among the black lines: muted greens
such as sage leaves take a readable share of a green pen rather than a trace
of it under black). Each pen
receives a full-size greyscale image whose darkness is that pen's coverage, so
the pens' hatching overlaps and blends. `--palette-split nearest` (the 0.2
behaviour) gives each pixel one pen: a pixel with meaningful chroma goes to the
pen with the closest hue angle, with chroma and lightness only breaking ties,
while a near-neutral pixel keeps the plain nearest-in-CIE-Lab choice; that pen
receives the luminance of its own pixels and white elsewhere. The filters and
the drawing algorithm then run once per pen, and geometry is simplified,
merged and sorted **within that pen only**. Paper masking is on by default in
palette mode so pale paper never becomes a light pen's drawing;
`--no-background` turns it off, `--background` forces it on for a single pen,
`--background-threshold` tunes the cut-off, and `--background-method global`
switches back to the old single-colour estimate. A very muted image can be
boosted before the split with `--saturation` or `--palette-adapt` so pixels
below the neutral cut-off join their hue family; the report of the factor used
is described under **Image Options**.

Pens draw light → dark, with a near-black pen (sRGB relative luminance `<=
0.02`) always last, so light ink never runs over black ink. The palette's own
order is only the stable tie-breaker for pens of equal lightness: it never
changes which pixel a pen receives, because separation still uses the order
given by `--palette`. Each pen that produced strokes becomes one Inkscape layer
named `layerN`, where `N` counts only the used pens from 1 in drawing order: an
unused pen gets no layer and does not shift the numbering. An inline list is
used exactly as given for separation, but its layers follow ink order.
`penpath info palettes` reports that drawing order in its `order` column; the
built-in `stabilo_88` definition table keeps its original order. `--pen` and
`--palette` cannot be combined: penpath reports a usage error instead of
choosing one silently. Without `--palette`, the default single pen draws the
whole image and produces a single layer, exactly as before. The library helper
behind both paths is `penpath.core.order_pens_for_drawing(pens)`.

With the `hatch`, `patch_hatch`, `flow_hatch` and `regions` PFMs, each pen's
hatching is also turned by `index * 30` degrees (its position in the palette,
modulo 180) so colour layers do not sit exactly on top of one another.
`regions` additionally shifts its lines by a fraction of the spacing, so a
pen that wraps back onto an earlier pen's angle interleaves between its
lines instead of overlapping them. Parts handed to another style with the
regions `treatments` setting get the same turn when that style is `hatch`,
`patch_hatch` or `flow_hatch`, and every style with a seed (e.g. `stipple`)
gets a different seed per pen, so its dots land elsewhere in each colour.
Segmentation stays shared; a single pen keeps the original directions.

A final **key layer** traces the working colour image's edges once, after paper
masking and saturation and before palette separation, and draws them on top of
the colour layers in one black layer. It is on by default in palette mode (more
than one pen) and off for a single pen; `--key-layer` forces it on and
`--no-key-layer` forces it off in either mode. The strokes reuse the already
tuned edge settings of the `outline` saved look through the library function
`penpath.core.key_layer_strokes(image)`, which returns deterministic strokes in
image pixel coordinates. In palette mode the key strokes join the palette's
near-black pen (relative luminance `<= 0.02`), which drawing order places last,
so colour-black strokes and key edges share one final layer. If the palette has
no black pen, penpath appends `Pen(name="key", color="#000000")` at the smallest
palette pen width as the last pen; a single pen with `--key-layer` gets that
extra layer too. The key pass does not change the Sketch Lines, `outline` style
or any other PFM. `--outline-method fdog` switches the key layer (and the
`outline` style) from Canny to flow-based DoG edges
(`OutlineSettings(edge_method="fdog")`, tunable with `fdog_sigma`, `fdog_tau`
and `fdog_flow` in the library).

#### Output Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--output PATH` | `-o` | — | Output SVG path, equivalent to the `OUTPUT_PATH` argument |
| `--no-vpype` | — | `false` | Skip vpype optimization (use direct SVG export) |
| `--vpype-path PATH` | — | `vpype` | Path to vpype executable |

`OUTPUT_PATH` and `-o/--output` name the same file; if both are given and differ,
exit 2 names both paths. A command-line output overrides `output.path` in a
`--project` file.

#### Reporting Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--quiet` | `-q` | `false` | Suppress progress, the working-resolution line and the final summary on stderr. Errors are still printed. |

#### Progress output

All `convert` messages go to stderr; stdout stays empty in every case. On a
terminal a live `rich` progress bar shows stage, percentage and elapsed time.
When stderr is redirected, each finished stage becomes one flushed plain line:

```
[1/6] Loading image... done in 0.1 s
[2/6] Downscaling image... done in 1.4 s
[3/6] Applying filters... done in 0.0 s
[4/6] Generating lines (PFM)... done in 19.1 s
[5/6] Optimizing geometry... done in 0.2 s
[6/6] Exporting SVG... done in 0.1 s
Done in 20.9 s
✓ SVG saved to: plot.svg
```

The downscale stage appears only when downscaling happens; masking adds a
`[n/N] Masking paper background...` stage and a `Paper colour: #...... (local
method); masked N% of pixels as no ink` line, and the key layer adds a
`[n/N] Tracing key edges...` stage. The working-resolution line is on stderr
too. `--quiet` removes all of it, including "SVG saved to"; errors remain and
the SVG is still written.

#### vpype

vpype is installed with penpath since 0.4.0 (before, it was the `vpype` extra;
`pip install "penpath[vpype]"` still works). It needs Python 3.11 to 3.13: vpype
1.15 declares `Requires-Python <3.14`, and penpath follows it. If the `vpype`
command is missing all the same, the run prints
`vpype not found, falling back to direct SVG export (install it with: pip install vpype)`;
penpath's own simplify → merge → sort still runs but vpype's extra
`linemerge → linesimplify → reloop → linesort` pass does not. `--no-vpype`
skips it on purpose; penpath writes the final SVG on both paths. Each used pen
gets an Inkscape layer `id="layerN"` with the pen name as `inkscape:label`, and
the page uses millimetres. No background rect is written, so `vpype read` sees
only pen strokes; paper colour is a preview/evaluate option (`--paper-color`,
default `#FFFFFF`). Do not feed the SVG back to `vpype read`: vpype takes the
layer number from digits in the label, so `stabilo_88_red` and
`stabilo_88_green` would merge.

The SVG records where the source image was placed on the page, in millimetres:

```xml
<metadata>
  <penpath:image-placement x="10.0000" y="20.0000" width="190.0000" height="160.0000"
      image-width="475" image-height="358" source-width="4080" source-height="3072"/>
</metadata>
```

`image-width`/`image-height` are the working size the drawing was made at;
`source-width`/`source-height` are the source image size. The placement
rectangle itself is always derived from the source image, so it does not move
when downscaling.

`penpath.core.svg_parse.get_image_placement(svg_path, image_size_px)` reads this
rectangle and ignores the size attributes; for SVGs without it, the image is
fitted to the page keeping its aspect ratio and centered. `penpath.core.svg_parse.parse_svg_strokes(svg_path)`
returns the plotted strokes as `PenStroke` objects in millimetres.

#### PFM Settings (Sketch Lines)

`-s KEY=VALUE` (short `-s`) sets any field of the selected PFM, including the
default `sketch_lines`. It is repeatable and wins over a preset, a saved look
and a project file. Booleans accept `true`/`false`, `1`/`0`, `yes`/`no` and
`on`/`off`; tuple fields such as `angle_range` take comma-separated values. An
unknown key, a bad value or an out-of-range number exits 2 naming the setting.
Paired limits are validated too: `min_length <= max_length`,
`erase_min <= erase_max`, `erase_radius_min <= erase_radius_max`,
`squiggle_min_length <= squiggle_max_length`, `min_velocity <= max_velocity`,
`min_frequency <= max_frequency`, `min_patch_size <= patch_size`, and Hatch's
`join_runs=true` requires `serpentine=true`.

The live list is in the CLI, so settings tables are not duplicated here:

```bash
penpath info pfms               # every PFM, its description and preset ids
penpath info pfm sketch_lines   # one PFM's fields, defaults and help
```

`penpath info pfms --format json` and `penpath info pfm NAME --format json`
give the same data for scripts. Every field of every PFM is reported there,
with its default and a one-paragraph help text; a field only belongs in this
document if `penpath info pfm NAME` does not report it.

**Example**: `penpath convert photo.jpg -s line_density=0.5 -s shading_enabled=true -s seed=42`

#### PFM Presets (`--pfm NAME`)

`--pfm` accepts a registered algorithm name (`sketch_lines`, `sketch_squares`,
`contour`, `stipple`, `spiral_sawtooth`, `hatch`, `squiggle`, `tsp`,
`triangles`, `edge_sketch`, `patch_hatch`, `flow_hatch`, `pen_and_ink`, `relief`, `regions`,
`wavefront`), a legacy bare preset name, or a
qualified `PFM:PRESET` id. A
preset supplies a bundle of that PFM's settings and `-s` overrides individual
values on top.

Run `penpath info pfms` for the complete, canonical list of preset ids — every
id is listed there, along with a one-line description of its PFM. Running
`--pfm NAME` with no preset uses that algorithm's defaults, which are its
recommended look; only a few clearly different alternatives are presets. The
legacy bare names `contour_portrait`, `contour_silhouette` and `stipple_fine`
still work; a bare name that exists only as another PFM's preset is rejected
with the qualified id in the message. Ids removed in 0.2.0 (the `engraving`,
`property_hatch` and `depth_blend_hatch` PFMs and presets such as
`sketch_lines:fine` or `hatch:crosshatch`) stop with a message naming what to
use instead. `-s` wins over the preset's value, and
an invalid key or value exits 2 naming the setting.

#### Filters (Applied in Order)

| Name | Params | Description |
|------|--------|-------------|
| `grayscale` | `method=luminance\|lightness\|average\|red\|green\|blue` | Convert to single channel |
| `threshold` | `level=0-255`, `dither=none\|floyd_steinberg\|ordered` | Binarize image (2 levels) |
| `posterize` | `levels=2-256`, `dither=none\|floyd_steinberg\|ordered` | Reduce to N tonal levels |
| `gaussian_blur` | `radius=float>=0` | Gaussian blur |
| `box_blur` | `radius=int>=0` | Box blur |
| `contrast` | `factor=float>=0` | Contrast adjustment (1.0 = no change) |
| `brightness` | `factor=float>=0` | Brightness adjustment (1.0 = no change) |
| `gamma` | `gamma=float>0` | Gamma correction (1.0 = no change) |
| `invert` | (none) | Invert colors (negative) |
| `equalize` | (none) | Global histogram equalisation of the luminance (colour kept) |
| `clahe` | `clip_limit=float (0,1]`, `tiles=int 2-64` | Local contrast equalisation (CLAHE): evens out contrast region by region; defaults 0.01 and 8 |
| `bilateral` | `sigma_color=float (0,1]`, `sigma_space=float (0,20]` | Edge-preserving smoothing: calms skin, sky and water while edges stay sharp; defaults 0.08 and 2.0 px |
| `tone_range` | `white_cut=float 0-0.5`, `black_lift=float 0-0.5` | Darkness up to `white_cut` becomes paper; black is lifted to `1 - black_lift` so shadows keep a paper gap; defaults 0 |
| `indication` | `strength=float 0-1`, `reach=float px`, `light=float 0-1` | Pen-and-ink "indication": light tones fade the farther they are from an edge, so lit surfaces stay paper while contours and shadows keep their hatching; defaults 0.7, 25 px, 0.5 |
| `depth_fade` | `depth=PATH` or `depth=auto` (required), `strength=float 0-1`, `softness=float (0,0.5]` | Lightens what is far so the near subject stands out. Needs a depth map of the same image (greyscale, near = white, 8- or 16-bit; make it with any depth tool or `penpath depth`; `depth=auto` makes and caches it during convert, needs `penpath[ml]`). The map is split into subject and background (Otsu), and background darkness is multiplied by `1 - strength`; defaults 0.6 and 0.03. Works with every PFM. Example and comparison: [face, flow_hatch and sketch_lines](images/depth-fade/face_depth_fade.png) |
| `shade` | `depth=PATH` or `depth=auto` (required), `strength=float 0-2`, `azimuth=degrees 0-360`, `elevation=degrees 5-85`, `height=float (0,5]`, `smooth=float px 0-20`, `form=float 0-1`, `background=bool` | Shades the subject by its 3D form: the depth map is lit like a plaster cast by a distant light from `azimuth` (compass degrees on the page, 315 = top left) and `elevation`, and the shading, relative to a flat surface facing the viewer, is added to the photo's darkness (`strength`): the side turned away from the light gets darker, the lit side lighter, flat parts keep their tone. `height` is the relief as a share of the long side, `smooth` blurs the depth first, `form` (share of the long side) takes out the depth's slope over larger distances so a turned head is not shaded on one whole side (0 keeps it). Only the near subject is shaded (split like `depth_fade`, fading in from its outline; thin near structures like whiskers are skipped) unless `background=true`. Defaults 1, 315, 45, 0.4, 1.5 px, 0.15, false. Works with every PFM. [Example](images/gallery/shade_flow_hatch_astronaut.png) |
| `soft_background` | `mask=PATH\|people\|any` or `depth=PATH\|auto` (one is required), `strength=float 0-1`, `blur=float px 0-50`, `contrast=float 0-1`, `floor=float 0-0.5` | Keeps the background but blurs and lightens it, so the subject stands out (a shallow depth of field). The subject comes from a mask (a cut-out with transparency, or greyscale with white = subject; `people` / `any` make it with the `penpath cutout` model during convert and cache it, needs `penpath[ml]`) or from a depth map, split like `depth_fade`. The blur only averages background pixels, so the subject leaves no halo; `contrast` pulls background tones towards their average (1 = unchanged, 0 = one flat tone: an even background with no dark or blank patches, same ink); background darkness is then multiplied by `1 - strength` and lifted to at least `floor`, so a high strength never fades it to blank paper (about 0.1 - 0.2 keeps a light, sparse texture); defaults 0.5, 3 px, 1 and 0. With `--palette` the softening runs on the colour image in CIE Lab before palette separation, keeping the background hue (a, b) while raising lightness, so a green background stays on the green pen instead of drifting to brown or fading to the key layer. Best with styles that draw absolute tone (hatch, patch_hatch, flow_hatch, stipple); `pen_and_ink` ranks tones within the picture, so a lighter background makes it draw the subject darker. [Example](images/gallery/soft_background_astronaut.png) |
| `vignette` | `mode=edges\|bottom\|subject`, `strength=float 0-1`, `inner=float 0-1`, `outer=float (inner,1]`, `power=float (0,5]`, `mask=PATH\|people\|any` or `depth=PATH\|auto` (subject mode only, exactly one), `floor=float 0-0.5` | Leave detail out on purpose, like a hand drawing: tone fades gradually towards the chosen edge or away from the subject, so the style draws fewer, sparser marks there (and, with an absolute-tone style, shorter ones). `edges` (default) fades from the centre outwards, `bottom` from the top down (an unfinished lower floor), `subject` from the subject outwards by distance (fractions of the diagonal; the subject comes from a mask or a depth map, split like `soft_background`, with `people`/`any`/`auto` resolved by convert). `inner` is where the fade starts and `outer` where it reaches full `strength` (defaults 0.35 and 0.85; `strength` default 0.8, `power` 1 = linear, `floor` 0; a small `floor` about 0.1 - 0.2 keeps a light sparse texture there instead of blank paper). Unlike `soft_background` (a mask split) and `depth_fade` (far vs near), the fade is a distance ramp, so detail thins gradually. Works with every PFM; best with absolute-tone styles. [Cathedral](images/gallery/vignette_cathedral_bottom.png) / [portrait](images/gallery/vignette_portrait_edges.png) |
| `kernel` | `name=sharpen\|unsharp\|motion_blur\|emboss\|laplacian\|log\|dog\|sobel\|prewitt\|scharr` or `matrix=ROWS` (one is required), `mix=float 0-3`, `sigma=float 0.3-20`, `size=int 2-51`, `angle=degrees`, `gain=float 0.1-20`, `normalize=bool`, `keep_image=bool` | Convolution kernel. A matrix is written rows separated by `;`, values by spaces (commas separate filter settings): `-f "kernel:matrix=0 -1 0;-1 5 -1;0 -1 0"`, odd and square up to 9x9, applied as written (correlation) with mirrored borders. Weights that add up to zero make an edge kernel: edges are drawn dark, darkening the image (`keep_image=true`, default) or alone on white (`false`), `mix` sets how dark and `gain` how strong an edge must be. Other kernels blend from the input (`mix=0`) to the result (`1`) and beyond; a custom matrix is divided by its sum unless `normalize=false`. `sigma` is for `unsharp`, `log`, `dog` and `emboss`; `size` and `angle` for `motion_blur` (`angle` also lights `emboss`). Best use: `kernel:name=unsharp,sigma=2,mix=1.5` before line styles (`contour`, `pen_and_ink`). [Comparison](images/kernel/kernel_comparison.png) |
| `levels` | `black=int 0-255`, `white=int 0-255`, `gamma=float 0.1-10` | Black and white points (clipped) and a mid-tone gamma (above 1 lightens), as in an image editor. The default linear auto levels (`--auto-equalize`) re-stretch the result, so the points matter only with `--no-auto-equalize`; the gamma always does. |
| `curve` | `strength=float -1 to 1`, `midpoint=float 0.05-0.95` | S-curve around `midpoint`: positive spreads the mid-tones (more contrast), negative flattens; the ends and the midpoint stay. |
| `channel_mix` | `filter=red\|orange\|yellow\|green\|blue\|auto` or `red=`, `green=`, `blue=` weights (each -2 to 2, sum > 0); `strength=float 0-1` | Colour to grey with chosen channel weights, divided by their sum; named filters as in black-and-white photography (red darkens blue skies, lightens skin). `auto` picks the weights from the photo so that colours that differ stay different in grey (contrast-preserving decolourisation, Lu, Xu and Jia 2012); it often picks one channel. `strength` blends from plain luminance (0) to the chosen weights (1, default). Returns greyscale: put it first in the chain. [Comparison](images/tone/colour_to_grey_comparison.png) |
| `hue` | `from=auto\|degrees`, `to=degrees\|pen:NAME`; `width=float (0,180]`, `chroma=float >0`, `min_chroma=float >=0`, `protect=skin\|none`, `mask=PATH\|people\|any`; optional `protect_mm=float >=0` (default 1), `smooth_mm=float >=0` (default 0.2); explicit pixel overrides `protect_px`, `smooth_px` | Rotate a smooth hue window in CIE Lab LCh before palette separation, so colours that sit between two pens (for example olive/khaki foliage between brown and green) go to the right pen. `from=auto` picks the largest chromatic cluster farther than 30 deg from every palette pen and prints the chosen hue; `to=pen:NAME` takes the target hue from a palette pen (the final colour name matches, e.g. `green`). `width` is the window half-width (default 40 deg), `chroma` boosts saturation at the window centre (1.6), `min_chroma` leaves pale/grey walls alone (12), `protect=skin` keeps faces unchanged (default on; the skin mask is dilated `protect_mm=1` mm and the shift weight is smoothed with sigma `smooth_mm=0.2` mm, scaled by the working resolution). Warm pixels inside the hue window change too (e.g. warm lights on the tree); document that in the result. Runs before separation like `channel_mix` and is applied ahead of the other filters, works with `mix` and `nearest`, and prints `Hue shift: from=auto chose ...` / `to=pen:... -> ...`. Project file: `filters` with a `hue` step; `mask=people`/`any` is resolved by convert like `soft_background`. Example: `-f hue:from=auto,to=pen:green`. |
| `shadows_highlights` | `shadows=float 0-1`, `highlights=float 0-1`, `radius=float px 1-200` | Lifts dark regions towards white and/or pulls light ones down, by the brightness of a blurred copy, so detail inside a region keeps its contrast. |
| `guided` | `radius=int px 1-50`, `eps=float 0.0001-1` | Edge-preserving smoothing with the guided filter (He et al. 2010): texture and grain smaller than the window go flat while edges stronger than about `sqrt(eps)` of black-to-white stay. Calms walls and sky for `hatch`; also removes fur and whiskers. Defaults 4 px and 0.01. [Comparison](images/tone/guided_comparison.png) |
| `denoise` | `strength=float 0-3`, `chroma=float 1-5` | Removes photo noise and grain (non-local means, Buades et al. 2005). The noise is measured in the image (Immerkaer's method) and the filtering scales with it, so a clean photo is left nearly unchanged: safe to use whenever a photo looks grainy (dim indoor, high ISO). `strength` 1 removes typical grain, 2 - 3 also flattens fine texture, 0 does nothing. Colour images are filtered in CIE Lab with the colour channels `chroma` times harder (default 2); with one pen the filter sees the grey image. About 1 - 4 s per working image. Helps the line styles most (`pen_and_ink`, `contour`, `edge_sketch`); `flow_hatch` and `hatch` barely notice grain. [Example](GALLERY.md#grainy-photos-denoise-first) |
| `kuwahara` | `radius=float px 1-12`, `sharpness=float 1-20` | Anisotropic Kuwahara (Kyprianidis 2009): smooths skin, sky and water into flat, calm tone while keeping edges sharp and directional texture (hair, grain) directional; stronger and more painterly than `bilateral`. About 2 - 6 s per working image at the default radius 4 px; sharpness 8. [Comparison](images/kuwahara/kuwahara_compare.png) |

**Example**: `-f grayscale -f "threshold:level=128,dither=floyd_steinberg" -f "gaussian_blur:radius=1.5"`

#### Examples

```bash
# Basic usage; name the output positionally or with -o
penpath convert photo.jpg
penpath convert photo.jpg plot.svg

# Filters and -s overrides together, reproducible with a fixed seed
penpath convert photo.jpg -o art.svg -f grayscale -f "posterize:levels=6,dither=floyd_steinberg" \
  -s line_density=0.4 -s shading_enabled=true -s seed=12345 --pen fine --paper a4

# Other PFMs: structured grid, continuous spiral, measured hatch, patch hatch
penpath convert photo.jpg -o grid.svg --pfm sketch_squares:crosshatch-grid -s seed=42
# No strokes across light areas: eyes and mouths stay separate islands
penpath convert photo.jpg -o grid-clean.svg --pfm sketch_squares:clean -s seed=42
# Strokes stay in the dark area they start in (no lines across lighter areas)
penpath convert photo.jpg -o grid-islands.svg --pfm sketch_squares -s bridge_contrast=0.3
penpath convert photo.jpg -o spiral.svg --pfm spiral_sawtooth -s seed=42
penpath convert photo.jpg -o crosshatch.svg --pfm hatch -s seed=42
penpath convert photo.jpg -o patches.svg --pfm patch_hatch -s seed=42
penpath convert photo.jpg -o flow.svg --pfm flow_hatch -s seed=42
# Regions with per-kind treatments (#279): busy parts in flow_hatch, calm parts in stipple
penpath convert photo.jpg -o regions.svg --pfm regions -s "treatments=busy=flow_hatch,smooth=stipple"

# Regions choosing each part's style from its texture automatically (#296)
penpath convert photo.jpg -o regions.svg --pfm regions -s auto_style=true
penpath convert photo.jpg -o regions.svg --pfm regions \
  -s auto_style=true -s debug_map=textures.png

`auto_style` measures each part's structure-tensor coherence at local and
broader scales, orientation dispersion, fine/coarse gradient energy and
orientation-histogram peak: flowing oriented texture that stays coherent at a
broader scale (fur, feathers, water) is drawn with `flow_hatch`; isotropic fine
grain (sand, gravel, foliage needles) and smooth calm areas are drawn with
`stipple`; straight regular structure (brick courses, window grids, planks) and
small dark detail keep their normal `regions` drawing (straight parts still
hatch along their courses). Explicit `treatments` always win over `auto_style`,
and a `skin` kind from `--skin` keeps its calm drawing over `auto_style`.
`debug_map=PATH` writes a PNG colouring each part by detected class (flow red,
grain yellow, regular blue, smooth green, detail dark) and a sidecar CSV;
`debug_csv=PATH` writes per-part features (`coherence`, `broad_coherence`,
`dispersion`, `fine`, `coarse`, `edge`, `peak`, angle and class) for tuning.
Smooth skin-coloured parts are not stippled without `--skin`, so faces keep
their normal calm drawing. Default `auto_style=false` leaves output unchanged.
`auto_style` costs about 1.4-1.6x plain `regions`: the per-part features are
small, most of the extra time is drawing the extra treatment styles
(`flow_hatch`/`stipple`) over the whole image and clipping them to parts.

# Engraving-style cross-hatching; a white background stays paper
# (family_cutout.png: made by `penpath cutout family.jpg`, see penpath cutout below)
penpath convert family_cutout.png -o ink.svg --pfm pen_and_ink -s depth=auto -s skin=auto

# Saved looks: sketch (the default) or outline
penpath convert photo.jpg --style outline -o outline.svg

# Project file (draws the project's own image; give a photo first to draw another one)
penpath convert --project my_project.yaml
penpath convert other_photo.jpg --project my_project.yaml -o other.svg

# Built-in palette or inline list (list order assigns colours; drawing is light → dark)
penpath convert photo.jpg --palette stabilo_88
penpath convert photo.jpg --palette "red=0.4,#E4002B;blue=0.4,#1B4C9E"

# Paper fit, margin forms, and --dpi which sizes only --fit none
penpath convert photo.jpg -o fit.svg --paper 190x190 --fit fit
penpath convert photo.jpg -o fill.svg --paper 190x190 --fit fill
penpath convert photo.jpg -o none.svg --paper 190x190 --fit none --dpi 300
penpath convert photo.jpg -o sides.svg --paper 190x190 --margin 20,5,20,5

# Background masking, original tones, working resolution, direct SVG export
penpath convert photo.jpg --palette stabilo_88 --background-method global --background-threshold 5
penpath convert photo.jpg --no-auto-equalize
penpath convert photo.jpg --max-resolution 800
penpath convert photo.jpg --no-downscale
penpath convert photo.jpg --no-vpype

# stdout stays empty: collect progress in a log, or silence stderr
penpath convert photo.jpg 2>convert.log
penpath convert photo.jpg --quiet

# Batch processing
for img in photos/*.jpg; do
  penpath convert "$img" -o "output/$(basename "$img" .jpg).svg" --project batch.yaml
done

# Debug the pipeline stages
penpath info image photo.jpg
penpath convert photo.jpg -f grayscale -f posterize --no-vpype -o debug.svg
```

---

#### Text captions

`penpath convert` can place single-stroke Hershey text on the page, on its own
layer. The fonts bundle the printable ASCII glyphs (`futural`, `scripts`,
`gothic` and others; `penpath text --help` lists the option). Every stroke is a
plain polyline, so no fills or font files are needed.

| Option | Default | Description |
|---|---|---|
| `--text STRING` | — | Add a caption (repeatable). The `--text-*` options below apply to every `--text` in the call. |
| `--text-font NAME` | `futural` | Hershey font (`futural`, `scripts`, `gothic`, ...). |
| `--text-size MM` | `12` | Font height in millimetres. |
| `--text-at H,V` | `right,bottom` | Anchor: `left\|center\|right,top\|middle\|bottom`. |
| `--text-relative-to [page\|drawing]` | `page` | Anchor to the drawable page margin or the drawing's ink bounding box. |
| `--text-position X,Y` | — | Explicit anchor point in millimetres instead of `--text-at`. |
| `--text-inset MM` | `2` | Inset from the page margin (or drawing ink) for anchors, so text does not touch the plot edge; 0 uses the edge. Project field: `text[].inset_mm`. |
| `--text-knockout MM` | `0` | Clear drawing strokes within this distance of the text, so the caption sits on clean paper (0 = off). Project field: `text[].knockout_mm`. |
| `--text-pen PEN` | main pen layer | Existing pen name, preset or inline pen spec. Without it text joins the main (last drawn) pen layer, so G-code does not ask for a redundant pen change; text is clipped to the paper margin. |

Repeated `--text` lines are stacked as one block (`1.2 x` size line spacing) in
the anchor's vertical direction; all lines without `--text-pen` share the same
`text` layer. Each placed line reports its final bounding box in millimetres on
stderr, e.g. `Text 'Feliz Navidad' box: x 140.0-195.0 mm, y 10.0-18.0 mm`.
Text that touches or comes within 1 mm of the drawing's ink prints a warning on
stderr unless `--text-knockout` clears that ink (it is still written; `--quiet`
silences it). In a project file use a `text:` list so each line can have its own
style, `knockout_mm`, or `line_index`/`line_count`/`line_spacing` stack:

```yaml
text:
  - text: Feliz Navidad
    font: scripts
    size_mm: 12
    at: right,top
    relative_to: page
  - text: "2026"
    font: futural
    size_mm: 9
    at: center,bottom
```

For a text-only SVG use `penpath text STRING -o out.svg` with `--font`,
`--size`, `--at` (default `center,middle`), `--position X,Y`, `--paper`,
`--margin` and `--pen`.

#### Frames

`--frame STYLE[:KEY=VALUE,...]` draws a decorative frame round the picture, in
the SVG, so it shows in the preview and plots on any machine. The picture is
made smaller to fit inside, so the frame stays within the paper margins and
never runs over the drawing. (`penpath gcode --frame` is something else: a plain
rectangle round the page, drawn first to check where the paper lies.)

| Style | Look | `size` (default) |
|---|---|---|
| `plain` | Straight lines | — |
| `rounded` / `cut` / `notched` | Rounded, diagonal or hollowed corners | Corner size (8 mm) |
| `oval` / `arch` | The drawing is clipped inside the shape | — |
| `band` | A diagonally hatched band between two lines | Band width (4 mm) |
| `corners` | Lines that cross into a square at each corner | Square size (6 mm) |
| `sketch` | Slightly wavy lines that overshoot the corners | Longest overshoot (3 mm) |

| Key | Default | Description |
|---|---|---|
| `lines` | `1` | Lines one inside the other (1 - 6); for `sketch`, passes over the same line. |
| `gap` | `1.5` | Distance between the lines, and between the hatches of `band`, in mm. |
| `size` | by style | See the table above, in mm. |
| `margin` | `0` | Blank paper outside the frame, on top of the paper margin, in mm. |
| `padding` | `2` | Blank paper between the frame and the drawing, in mm. |
| `around` | `picture` | `picture` fits the frame to the picture; `page` to the paper margins. |
| `seed` | `0` | The wobble of `sketch`. |

`--frame-pen PEN` draws the frame with an existing pen's name, a preset or an
inline pen, as its own layer; without it the frame joins the main pen's layer.
Text can sit in the frame's line: `--text-inset 0` puts it on the edge and
`--text-knockout` opens the lines round it.

```bash
penpath convert photo.jpg -o framed.svg --frame rounded:lines=2,gap=2
penpath convert photo.jpg -o oval.svg --frame oval --frame-pen "0.5,#B01020"
```

In a project file the keys have their full names:

```yaml
frame:
  style: rounded
  lines: 2
  gap_mm: 2
  size_mm: 10
  pen: "0.5,#B01020"
```

### `penpath depth` — Make a depth map (optional `ml` extra)

```
penpath depth IMAGE [-o OUTPUT] [--tiles] [--no-download] [--no-auto-orient]
```

Writes a 16-bit greyscale PNG (near = white, default `<image>_depth.png`) for
the `depth_fade` and `shade` filters, `relief` and `pen_and_ink`. Needs
`pip install 'penpath[ml]'` (onnxruntime). The model is Depth Anything V2 Small
(Apache-2.0, `onnx-community/depth-anything-v2-small`, pinned revision,
SHA-256 checked), downloaded once (99 MB) into the platform cache folder
(`PENPATH_CACHE_DIR` overrides it; see [Environment Variables](#environment-variables)).
About 1.2 s and 0.3 GB per photo on a 4-core laptop.

| Option | Description |
|--------|-------------|
| `-o, --output PATH` | Depth map to write |
| `--tiles` | Whole-image pass plus four overlapping tiles: more detail in small subjects (a face in a full-body shot); about 6 s and 0.5 GB |
| `--no-download` | Fail instead of downloading the model |
| `--no-auto-orient` | Keep the stored pixel orientation (match `convert --no-auto-orient`) |

Instead of a file, `depth=auto` (in `-f depth_fade:depth=auto`, `-f shade:depth=auto` or
`-s depth=auto` for `pen_and_ink`) makes the map during `convert`, once per
photo, and caches it; filters and PFM share the same map.

### `penpath cutout` — Remove a photo's background (optional `ml` extra)

```
penpath cutout IMAGE [-o OUTPUT] [--subject people|any] [--background COLOUR]
                     [--point X,Y]... [--exclude X,Y]... [--box L,T,R,B]
                     [--part auto|whole|part|detail]
                     [--no-clean] [--no-refine] [--no-download] [--no-auto-orient]
```

Writes a PNG with a transparent background (default `<image>_cutout.png`),
keeping the people, or the main subject with `--subject any`. Feed it to
`penpath convert`: transparent pixels are paper, so nothing is drawn behind the
subject. Needs `pip install 'penpath[ml]'` (onnxruntime). The models run on the
CPU and are downloaded once into the platform cache folder (`PENPATH_CACHE_DIR`
overrides it; see [Environment Variables](#environment-variables)) (pinned
files from the rembg project's releases, SHA-256 checked):

| `--subject` | Model | Licence | Download | Per photo (4-core laptop) |
|-------------|-------|---------|----------|---------------------------|
| `people` (default) | U²-Net human segmentation, 320 px input | Apache-2.0 | 176 MB | about 1.2 s, 1.1 GB |
| `any` | IS-Net (DIS) general use, 1024 px input | Apache-2.0 | 179 MB | about 3 s, 1.7 GB |

`people` keeps every person in a group photo, also people further back, but
only people: what they hold or lean on (a helmet, a ball, a pet in their arms)
is removed as background. Use `any` for toys, animals and objects, and for a
person with something they hold; it keeps the main subject as a whole, at the
cost of sometimes keeping a bit of what it stands on.

**Point at what to keep.** When neither model keeps the right thing (only the
helmet, one person of a group, the whole Santa and not just his face), give
`--point X,Y` on it, in pixels from the top left of the photo as an image viewer
shows it. Add more `--point`s to join things, `--exclude X,Y` for what to leave
out, or give `--box LEFT,TOP,RIGHT,BOTTOM` round it. This uses MobileSAM (a
small Segment Anything, Apache-2.0) instead of `--subject`: two files, 45 MB
together, about 1.3 s to read the photo and 0.1 s to answer on a 4-core
laptop; penpath's own ONNX conversion of the published weights, on the
`models-v2` release. One point is ambiguous (a point on a cheek could mean the
face, the head or the whole person): the model answers whole / part / detail,
`--part auto` takes the answer it is surest of, `whole`, `part` and `detail`
choose by size. Answers covering under 0.5 % or over 95 % of the photo are
skipped.

| Option | Description |
|--------|-------------|
| `-o, --output PATH` | PNG to write |
| `--subject people\|any` | Which model (see above) |
| `--point X,Y` | Keep the object at this pixel (repeatable); uses MobileSAM instead of `--subject` |
| `--exclude X,Y` | Leave out what is at this pixel (repeatable, with `--point` or `--box`) |
| `--box L,T,R,B` | Keep the object inside this box (pixels) |
| `--part auto\|whole\|part\|detail` | Which of the model's answers to keep (default `auto`) |
| `--background COLOUR` | Fill the removed background with a colour (e.g. `white`) instead of transparency |
| `--no-clean` | Keep small stray parts and holes (by default parts smaller than 15 % of the largest are dropped and holes filled) |
| `--no-refine` | Keep the model's soft edge. By default the edge is snapped to the photo's own edges (colour guided filter, no model), so a drawing of the cut-out gets one outline at the real edge |
| `--no-download` | Fail instead of downloading the model |
| `--no-auto-orient` | Keep the stored pixel orientation (match `convert --no-auto-orient`) |

```bash
penpath cutout family.jpg                      # family_cutout.png, transparent background
penpath convert family_cutout.png -o family.svg
penpath cutout teddy.jpg --subject any --background white
penpath cutout face.jpg --point 160,750                      # only the helmet he holds
penpath cutout face.jpg --point 440,500 --point 160,750      # the astronaut and his helmet
penpath cutout santa.jpg --point 264,245 --part whole        # all of Santa, not just the face
```

### `penpath parts` — Suggest the parts of a photo

```
penpath parts IMAGE [-o FOLDER] [--method objects|colour] [--mask FILE]... [--grid N]
                    [--advise] [--force] [--no-download] [--no-auto-orient]
```

Splits a photo into parts (sky, building, windows, a person, a scarf) to draw
each its own way with `layers` in a project file. Writes a folder (default
`<image>_parts`) with:

- `part_01.png`, `part_02.png`...: one mask per part (white = inside). Together
  they cover the whole photo.
- `overview.png`: the photo with the parts tinted and numbered.
- `layers.yaml`: a `layers` section to copy into a project file. The parts are
  often finer than you want (a sky in two pieces): put their masks in one layer
  to group them, then give the layer a style, a density or `blank: true`.

| `--method` | Finds | Needs | Per photo (4-core laptop) |
|------------|-------|-------|---------------------------|
| `objects` (default) | What belongs together, whatever its colours: people, animals, sky, buildings | `penpath[ml]`, MobileSAM (45 MB, Apache-2.0) | 10 - 30 s |
| `colour` | Areas of one colour: buildings and landscapes with clear colours; poor on faces and fur | Nothing more | a few seconds |

**Your own regions.** `--mask FILE` puts a region you made on top of the
suggestions, as it is; repeat it for more (the first wins). It can be a black
and white picture from any editor, or what `penpath cutout --point X,Y` writes
for the object you point at.

**Suggested groups and styles.** `--advise` puts parts of like colour and texture
in one layer of `layers.yaml` (your own regions stay apart) and chooses how to draw
each layer:

| Part | Drawn as |
|------|----------|
| Calm area at the edge of the photo: sky, a blurred background | `blank: true` |
| Flowing texture: fur, feathers, petals | `flow_hatch` |
| Grain: leaves, grass | `patch_hatch` |
| Straight structure: walls, planks | `hatch` |
| Anything else, and groups under 3 % of the photo | the main style |

It does not know what the parts show, so look it over: a stone wall may join the
tree trunk in front of it. The masks stay one per part, so a group is easy to undo.

| Option | Description |
|--------|-------------|
| `-o, --output FOLDER` | Folder to write |
| `--method objects\|colour` | How to find the parts (see above) |
| `--mask FILE` | A region of your own (repeatable); these get the first numbers |
| `--grid N` | `objects`: points to look at along the long side, 2 - 32 (default 12). More find smaller parts; the time grows with the square |
| `--advise` | Group the parts in `layers.yaml` and suggest how to draw each (see below) |
| `--force` | Replace the parts already in the folder |
| `--no-download` | Fail instead of downloading the model |
| `--no-auto-orient` | Keep the stored pixel orientation (match `convert --no-auto-orient`) |

```bash
penpath parts olive_tree.jpg                            # olive_tree_parts/
penpath parts cathedral.jpg --method colour             # no model needed
penpath parts owl.jpg --advise                          # grouped, with styles
penpath cutout face.jpg --point 160,750 -o helmet.png   # your own region...
penpath parts face.jpg --mask helmet.png                # ...on top of the suggestions
```

### `penpath erase` — Remove objects from a photo (optional `ml` extra)

```
penpath erase IMAGE [-o OUTPUT] ([--point X,Y]... [--exclude X,Y]... [--box L,T,R,B]
                     [--part auto|whole|part|detail] | --mask MASK)
                    [--grow PX] [--save-mask PATH] [--no-download] [--no-auto-orient]
```

Fills the objects you point at with plausible background and writes the photo
(default `<image>_erased.png`), so a lamp post behind a head or a bin in a
landscape is never drawn. Point at what to remove the same way as
`penpath cutout --point` (MobileSAM finds the object; repeat `--point` for
several, `--exclude` what to keep), or give a `--mask` image: white, or opaque
in an image with transparency, is erased. Then draw the result with
`penpath convert` as usual.

The filling is done by LaMa (big-LaMa weights, Apache-2.0; the OpenCV model
zoo's ONNX file, 93 MB, downloaded once and SHA-256 checked), about 8 s per
photo on a 4-core laptop. The model sees a 512 x 512 square, so penpath cuts a
square round the region (twice its size, at least 512 px) and copies back
only the erased pixels: the rest of the photo stays exactly as it was.

Before filling, the region is grown a little (`--grow`, default 0.8 % of the
photo's long side): a mask that stops exactly at an object's edge leaves its
rim, and LaMa continues the rim as a ghost of the object. Erase reflections
too (a mountain erased from a lake photo still shows in the water), and
expect big objects in front of busy backgrounds to come back as a plausible
but invented scene.

| Option | Description |
|--------|-------------|
| `-o, --output PATH` | Image to write |
| `--point X,Y` | Erase the object at this pixel (repeatable) |
| `--exclude X,Y` | Keep what is at this pixel (repeatable, with `--point` or `--box`) |
| `--box L,T,R,B` | Erase the object inside this box (pixels) |
| `--part auto\|whole\|part\|detail` | Which of MobileSAM's answers (see `penpath cutout`) |
| `--mask PATH` | Erase where this image is white or opaque, instead of pointing |
| `--grow PX` | Grow the region by this many pixels first (default 0.8 % of the long side) |
| `--save-mask PATH` | Also write the erased region (white), to check it or edit and reuse it with `--mask` |
| `--no-download` | Fail instead of downloading a model |
| `--no-auto-orient` | Keep the stored pixel orientation (match `convert --no-auto-orient`) |

```bash
penpath erase face.jpg --point 160,750 -o no_helmet.jpg     # the helmet he holds
penpath convert no_helmet.jpg -o astronaut.svg --pfm pen_and_ink -s skin=auto
penpath erase street.jpg --mask lamp_post.png               # a mask painted in any editor
```

### `penpath upscale` — Enlarge a small photo 4x (optional `ml` extra)

```
penpath upscale IMAGE [-o OUTPUT] [--no-download] [--no-auto-orient]
```

Writes the photo 4x larger as a PNG (default `<image>_x4.png`), with sharp
edges and JPEG artifacts cleaned, for small or JPEG-damaged photos that
otherwise draw blurred, with stray marks. `convert --upscale` does the same
in one step. The model is Real-ESRGAN `realesr-general-x4v3` (BSD-3-Clause,
5 MB), converted to ONNX for penpath (same weights; script and checksum on the
[`models-v1` release](https://github.com/sermelo/penpath/releases/tag/models-v1)),
downloaded once into the platform cache folder (`PENPATH_CACHE_DIR` overrides
it; see [Environment Variables](#environment-variables)) and SHA-256 checked.
About 2 s for a 300 px photo on a 4-core laptop; photos up to 2 MP (bigger ones
gain nothing). Transparency is kept.

| Option | Description |
|--------|-------------|
| `-o, --output PATH` | PNG to write |
| `--no-download` | Fail instead of downloading the model |
| `--no-auto-orient` | Keep the stored pixel orientation (match `convert --no-auto-orient`) |

```bash
penpath upscale thumbnail.jpg                  # thumbnail_x4.png
penpath convert thumbnail.jpg -o drawing.svg --upscale
```

### `penpath gui` — Desktop app (optional `gui` extra, early)

```
penpath gui [PATH]
```

Opens the penpath window (PySide6; `pip install "penpath[gui]"`). PATH, if
given, is a photo, a session folder (`NAME.penpath`) or a drawing (an SVG, or
G-code written by `penpath gcode`). Without the extra it prints what to install
and exits with code 1. The [GUI guide](GUI.md) walks through it with
screenshots; this section lists every menu and button.

- **File**: Open photo (starts a session, not saved until Save), Open session,
  Open drawing, Save, Save as (makes `NAME.penpath`, see the session folder in
  `penpath.core.session`), Export (Ctrl+E, see below), Quit. Save as also works
  for a session with steps (the whole tree, its pictures and computed results are
  copied).
- **Never losing a session**: every new step, rename, note or pin is written at
  once (atomically) and job statuses every two minutes. A session with a folder is
  saved into it; an unsaved one (a photo opened, no Save as yet; the title starts
  with `*`) into a recovery folder in penpath's user data folder. Closing (or
  opening something else) with an unsaved session that has steps asks Save as /
  Don't save / Cancel. If penpath stops without closing, the next `penpath gui`
  offers to restore the session (Restore / Discard / Later) and queues the jobs that
  were not finished again. A session folder another running penpath has open is
  refused (Open anyway is offered).
- **After a penpath upgrade**: old results are still shown, marked "made with
  penpath X" in the status bar, and redrawn when you look at them. Steps whose saved
  settings this penpath no longer accepts (a style or setting removed) are listed
  when the session opens, with the failing keys: *Edit...* makes a fixed copy from
  `key = value` lines (delete a line to leave that setting out), *Revert* goes to
  the last step above that loads. Nothing is changed silently.
- **View**: zoom in/out (also the mouse wheel, at the cursor), Fit, Actual size;
  drag to pan; Show travel (pen-up moves as thin grey lines); Layers (show or hide
  each pen layer of a drawing); the History, Inspector and Options docks; Theme
  (Light, Dark, or System to follow the desktop; remembered between runs).
- **History** dock: the session's steps as a tree with their status (queued,
  running with its stage, ready, failed or cancelled with the reason on hover,
  stale), a star on pinned steps and a colour per variant group; hovering shows a
  thumbnail and what the step changed. Clicking a step makes it active (above the
  tree, a breadcrumb links back to every step on its path). A drawing step is
  computed in the background, a quick draft first, then the full result, and
  shown as each arrives; results are kept in the session's `cache/`.
- Right-click a step: Rename, Note, Pin/Unpin, Cancel job or Retry, Edit as new
  branch (type `key = value` lines; the later steps are replayed onto the new
  branch), Disable step (replays the later steps without it), Delete branch
  (asks first, shows how many steps go; pinned steps and open variant groups
  need a second confirmation).
- **Edit**: Undo goes to the parent step (Ctrl+Z), Redo back down (Ctrl+Shift+Z).
- **Inspector** dock: the active step's settings in five tabs, made from the
  project models, so every option the CLI has shows up here too.
  - **Image**: the filter chain (add, move up/down, switch on/off, arguments as
    `key=value, ...`, remove), image steps (Crop / rotate..., Cut out..., Erase...,
    Upscale 4x, Denoise with a strength; each makes a new step with its picture
    stored in the session, or in an unsaved session's recovery folder until Save
    as), and the image options.
  - **Style**: the drawing style and a preset, *Choose parts...* (below), then the
    style's settings.
  - **Pens**: a single pen (colour picker, width, type) or a palette, each pen's
    colour, name and width.
  - **Page**: a paper size, then width, height, margin (one number, or four),
    background colour and fit.
  - **Text**: texts on the page (text, font, size, anchor, ...), add and remove.

  Numbers have a slider when their range is closed; a seed has a dice (new
  random seed) and *auto*. In a session *auto* is turned into a fixed seed when
  the step is applied (picked from the step's settings, so the draft preview
  shows the same drawing), so a step draws the same every time, also after its
  cache is gone; `penpath convert` keeps *auto* as a new drawing every run. A changed field turns blue
  with a reset button, its tab gets a dot, and rarely used settings are folded
  under *Advanced*. The search box shows only the matching settings in every tab.
  Edits are a draft: after a short pause a low-resolution preview is computed
  and shown; **Apply** (Ctrl+Return) records all the changes as one new step
  (an image, drawing or text step, by what changed) and **Discard** drops them.
  Leaving the step with a draft (selecting another step, undo, opening a file,
  closing) asks: Apply, Discard or Stay. A setting that does not validate shows
  why (e.g. *max_spacing must be at least spacing*) and Apply waits.
- **Image editors** (Inspector > Image):
  - *Crop / rotate*: turn by 90° or type any angle (the canvas grows, corners
    white), then drag the frame or its eight handles, or type left/top/width/height
    in pixels; *Aspect* holds the frame to 1:1, 4:3, 3:2, 16:9, A paper or the
    picture's own shape.
  - *Cut out*: with no marks the subject model finds the subject (people or any);
    keep points, leave-out points and a box send it to MobileSAM instead (as
    `penpath cutout --point/--exclude/--box`), with *Part* and edge snapping.
  - *Erase*: paint with a brush (its size in pixels) or drag rectangles; *Grow*
    widens the region first (auto: 0.8 % of the long side), then LaMa fills it.

  Both mask editors show the picture as it is, the mask, or the result; *Preview*
  computes the last two in the background (with Cancel) and *Apply* reuses a
  preview that still matches the marks. Marks have their own Undo / Redo
  (Ctrl+Z / Ctrl+Shift+Z) and Clear. Apply makes one step.
- **Parts of the photo** (Inspector > Style > *Choose parts...*): the
  [`layers`](#project-file-format-projectyaml) of a project file, without writing it. Suggests the parts
  as `penpath parts` does (`objects` or `colour`), in the background and with Stop. Click parts on
  the photo or in the list to select them, then Merge, Split or Rename them and draw
  them in the main style, another style or preset, with fewer lines, with their own pen, or as
  blank paper.
  *Group alike* and *Suggest styles* do what `penpath parts --advise` does.
  Brush, Rectangle, Object (a click) and Box (MobileSAM finds the outline) mark an area
  that becomes a new part, joins the selected one or is taken away from it; Suggest parts
  keeps those. Undo / Redo inside the window. Apply makes one drawing step, with the masks stored in
  the session; the window opens on such a step with its parts. The drawing itself needs a single pen, not a palette, as `layers`.
  *Crop / rotate* crops the masks too. When a replay leaves out a crop, masks that no
  longer fit the picture make the step fail with the reason: choose the parts again.
- **Image steps run in the background**: the status bar shows what runs, a
  progress bar and Cancel; the window stays usable. A step needing a model that is
  not downloaded yet first says which (name, size, licence) and downloads it with
  progress when you agree. Image steps that a replay (Edit as new branch, Disable
  step) left *stale*, because the picture they start from changed, run again by
  themselves when they or a step below them is shown or exported.
- **Jobs** (toolbar): running and queued jobs with Cancel; failed or cancelled
  steps with Retry and Details.
- **Export** (toolbar, File menu, or right-click a step): writes files from the
  current step, a pinned one or a variant: the SVG, G-code for a machine profile
  chosen in the dialog (not a step: one drawing, any machine), and the project YAML
  with the `penpath convert --project ...` command that reproduces it (Copy button).
  File names come from the step's name; the default folder is the session's
  `exports/`. Existing files are only replaced after asking. A step whose full
  drawing is not made yet is queued, and Export is enabled when it is ready.
  The dialog shows the plot numbers for the chosen profile and warns when the
  drawing had to be moved or shrunk to fit the bed.
- **Plot numbers** (status bar, right): ink length, pen lifts and pens of the
  drawing shown, and the plot time on the last profile exported to (hover for
  strokes, pen-up travel and bed warnings).
- **Style gallery** (View > Style gallery, Ctrl+G, or the toolbar): every style and
  preset (as in `penpath compare`) drawn as a quick draft on the active step's
  picture, the cards in view first, the rest as you scroll. A search box (names and
  descriptions) and a family filter (lines and outlines, hatching, dots and meshes,
  one line) narrow the grid; clicking a card shows it larger with its description.
  **Use** (or double-click) adds a drawing step in that style; **Use & edit** puts
  it in the Inspector as a draft to tune before Apply; tick several cards and
  **Try in parallel** to make a variant group, one branch per style (more than 12
  asks first). The cards follow the active step: selecting another step redraws them.
- **Variations** (the "Vary..." button at the end of every Inspector setting and
  next to the style type, or **Try variations...** on a step's right-click menu):
  one row per setting, its values given as a comma-separated list (YAML items, so
  `[1, 2]` is one list value), a range (from, to, how many values; the default is
  half to one and a half times the current value, inside the setting's limits) or
  ticked choices (switches and drop-downs, the style type). Several rows give every
  combination; rows of different step kinds (an image option and a style setting)
  give a chain per variant, an image step then a drawing step. The dialog shows how
  many variants that is, how many are drawn already (same results in the session's
  cache) and about how long the others take (from the time the step's last drawing
  or draft took), with an optional group name. **Make variants** adds them as one
  group under that step and draws them in the background; the step you are on does
  not change, and more than 12 asks first.
- **Compare** (View > Compare, Ctrl+K, the toolbar, or **Compare group...** on a
  variant's right-click menu): a grid of a group's variants, the pinned steps or
  every drawing. Each tile shows its drawing (zoom with the slider or the wheel,
  the same on every tile, and dragging one scrolls them all), and once its full
  drawing is made: ink, plot time (with the machine chosen last in Export), lifts
  and strokes. **Score likeness** works out how much each drawing looks like the
  photo, in the background (slow; kept with the drawing). Sort by any of them.
  Per tile: Focus, Pin, Export, Vary, Delete, and Cancel or Retry while it is
  queued or has failed; a result from an older penpath says so. Tick tiles for
  **Compare two** (a divider to drag across the pair, or Flicker between them),
  **Export selected...** (a folder, a name pattern with `{n}`, `{label}`, `{id}`,
  `{group}`, `{pfm}`, default `{n:02d}_{label}`, and the formats; every name is
  checked before anything is written) or **Contact sheet...** (a PNG of the ticked
  tiles, or all, with their numbers). **Resolve group...** keeps the group's
  pinned steps and deletes the others, after asking.
- **Options** (bottom dock): the variants of every group not yet resolved, one
  section per group, then the pinned steps, as thumbnails with label and status
  (running stage, failed). Click one to show it; right-click for the step menu.

```bash
penpath gui                     # empty window
penpath gui owl.jpg             # open a photo
penpath gui owl_plot.svg        # look at a drawing, layer by layer
```

### `penpath session` — GUI sessions from the terminal

```
penpath session new PHOTO [FOLDER]
penpath session add SESSION STEP [OPTIONS]
penpath session vary SESSION STEP --set KEY=A,B,C [--range KEY=START:STOP:COUNT] [OPTIONS]
penpath session tree SESSION [--json]
penpath session export SESSION NODE [--svg] [--gcode PROFILE] [--project] [-o FOLDER]
penpath session clean SESSION [--limit SIZE | --all] [--dry-run]
```

The session folders of `penpath gui` (`NAME.penpath`), driven from a terminal: a
session started here opens in the window, and the other way round. A session is a
tree of steps over one photo; each step is a node (`n1`, `n2`, ...) holding the
whole project after it, and one node is *active* (new steps go under it). Every
command reads the folder, changes it and saves it again. A step whose style's
seed is left unset gets a fixed one (from its settings), so it draws the same
every time; set `pfm.settings.seed` to choose another.

- **`new PHOTO [FOLDER]`**: starts a session (default folder: the photo's name +
  `.penpath`, in the current folder). The photo is copied into `source/`; the root
  `n1` has `penpath convert`'s default settings.
- **`add SESSION STEP`**: adds one step under the active node, or `--at NODE`, and
  makes it active. `--label TEXT` names it (default: what it sets).
  - `image`, `draw`, `finish` take `--set KEY=VALUE` (repeatable) with dotted
    project keys as in a project file (`pfm.settings.spacing`, `image.contrast`,
    `paper.margin_mm`, `text`); values are read as YAML (`1`, `0.5`, `true`,
    `[1, 2]`, text). `--set pfm=ID` swaps the style (`flow_hatch`,
    `stipple:fine`), keeping the seed. An unknown key or a value the project
    refuses changes nothing.
  - `cutout` (`--subject people|any`, or `--point X,Y` / `--exclude X,Y` / `--box
    L,T,R,B` / `--part` as in `penpath cutout`), `erase` (`--point`/`--box` or
    `--mask PNG`, `--grow`), `upscale`, `denoise` (`--strength`, `--chroma`) make
    a new picture, stored in the session's `assets/`. `cutout`, `erase` and
    `upscale` need the `ml` extra; `--no-download` fails instead of downloading a
    model. Crop/rotate is GUI-only.
- **`vary SESSION STEP`**: one `image`, `draw` or `finish` step per combination
  of values, as siblings under the active node (or `--at NODE`) in a new variant
  group (`--name`); the active node does not move. `--set KEY=A,B,C` lists values
  (a YAML flow list, so `--set x=[1,2],[3,4]` gives two lists), `--range
  KEY=START:STOP:COUNT` spaces them evenly; several give the cross product.
  Duplicates are dropped; more than 12 variants need `--yes`.
- **`tree SESSION`**: every node with its kind, label and status (`new`, `ready`,
  `failed`, ...), pins, variant group and the active node. Steps whose saved
  settings this penpath no longer accepts are listed with the failing keys (the
  GUI offers to repair them). `--json` prints the same as JSON (`nodes`,
  `groups`, `active`, `saved_with`).
- **`export SESSION NODE`**: writes the node's drawing (`--svg`, the default),
  G-code (`--gcode PROFILE`) and project YAML (`--project`, plus the `penpath
  convert --project ...` command that reproduces it) into `-o FOLDER` (default:
  the session's `exports/`), named after the node's label (`--name`). Existing
  files are an error unless `--overwrite`. A drawing not made yet is made now
  (with vpype unless `--no-vpype`, progress unless `-q`) and kept in the session's
  `cache/`, where the GUI finds it; the node is then `ready`.
- **`clean SESSION`**: shrinks the session's `cache/` folder to `--limit SIZE`
  (`500M`, `1G`, `0`; default `2G`, the GUI's limit), least recently used results
  first, or removes everything that can be rebuilt (`--all`). Results of the
  active node, pinned nodes and open variant groups are kept. `--dry-run` only
  says how much could be freed. The GUI does this itself when it saves.

A session folder another running penpath has open (its `open.lock`) is not
written to or cleaned; close it there first, or pass `--force`. `tree` and
`clean --dry-run` only read.

```bash
penpath session new owl.jpg                                   # -> owl.penpath, root n1
penpath session add owl.penpath cutout --subject any          # n2: cut out (any)
penpath session add owl.penpath draw --set pfm=flow_hatch     # n3
penpath session vary owl.penpath draw --set pfm.settings.seed=1,2,3 --name seeds
penpath session tree owl.penpath
penpath session export owl.penpath n4 --gcode aquila --project
penpath gui owl.penpath                                       # same session in the window
```

### `penpath preview` — Simulate a plot as an image

Render an SVG's or G-code file's pen strokes with the core plot simulator, so
you can check how the finished plot will look before plotting. The input format
is chosen by suffix: `.gcode` is interpreted as G-code, everything else as SVG.

```bash
penpath preview DRAWING -o OUTPUT [OPTIONS]
```

#### Arguments

| Argument | Description |
|----------|-------------|
| `DRAWING` | SVG (penpath SVG or plain stroke SVG) or `.gcode` file written by `penpath gcode` |

#### Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--output PATH` | `-o` | — | Output image path (required, PNG) |
| `--dpi FLOAT` | — | `101.6` | Resolution in **real dots per inch**, converted with `/25.4` |
| `--px-per-mm FLOAT` | — | `4.0` | Resolution in **pixels per millimetre** |
| `--force` | — | `false` | Render even if the raster exceeds 40 MP (bypasses only the pixel budget) |
| `--paper-color COLOR` | — | `#FFFFFF` | Paper background colour (hex or named CSS colour) |
| `--layer LABEL` | — | all | Only preview this pen layer (layer label or id; for G-code, the pen name; bed and page outlines stay visible) |
| `--travel/--no-travel` | — | `false` | Draw pen-up travel moves as thin light lines |

`--dpi` and `--px-per-mm` are mutually exclusive (exit 2), each finite and
greater than zero, including with `--force`; 4 px/mm is about 101 DPI. The 40 MP
budget is checked before allocation, so an over-limit request writes no file:

```
Error: Render too large: renders 148000x210000 px (31080.0 MP), above the 40 MP limit. Lower --px-per-mm (or --dpi) or pass --force.
```

`--force` skips only that check. An SVG page size comes from `width`/`height` or
`viewBox` (else A4); G-code with a known profile uses the bed and draws thin grey
bed and page outlines under the ink. All messages go to stderr.

#### Previewing G-code

A `.gcode` file is interpreted for `G0`/`G1`, `Z` and `F`; everything else is
ignored and **arcs (`G2`/`G3`) fail with a clear error**. The header carries the
profile, `page=WIDTHxHEIGHT` (three decimals), `place=<name>`, `page_origin=XxY`
and Z heights; a pen at or below `z_touch` draws (or `z_down` when no touch is
declared). A file without a header uses its lowest Z as "down".

With an installed profile the canvas is the bed in pen space, Y drawn downwards;
the header's `page_origin` places the page (older headers fall back to
`page_origin_mm()`). Strokes are inverted from nozzle to page space with that
origin, pen offset and `bed.invert_y`, so ink matches the reviewed SVG even when
the page is smaller than the bed or uses `reachable_corner`. Thin grey bed and
page outlines (0.2 mm, `#A0A0A0`) are always drawn under the ink and are not
filtered by `--layer`; without a usable profile the canvas stays page-sized.

Layers use their pen's width and colour from the built-in presets; an unknown pen
renders black at 0.3 mm. A `penpath gcode --frame` rectangle is ink, so it shows
in the preview; its `; frame pen=NAME` comment lets `--layer NAME` select it even
when its pen differs from the drawing's.

#### Showing pen-up travel

`--travel` adds thin light grey (0.1 mm, `#C8C8C8`) pen-up moves: for an SVG the
gaps between consecutive strokes, for G-code the gaps between drawn strokes.
Both use the two-point rule with a 0.01 mm gap threshold from
`penpath.core.svg_parse.parse_svg_strokes(..., include_pen_up=True)`. Travel is
drawn under the ink. `--no-travel` (default) is byte-for-byte the old PNG;
`--travel` also works with `--layer`.

#### Examples

```bash
penpath preview plot.svg -o preview.png
penpath preview plot.svg -o preview.png --px-per-mm 20 --paper-color "#F5F5DC"
penpath preview plot.svg -o fine.png --layer fine
penpath preview plot.svg -o travel.png --travel

# Inspect a preset before plotting, then check G-code against the reviewed SVG
penpath convert santa.jpg -o santa_grid.svg --pfm sketch_squares:crosshatch-grid -s seed=42 --max-resolution 384 --no-vpype
penpath preview santa_grid.svg -o santa_grid.png --px-per-mm 4
penpath gcode card.svg --profile generic -o card.gcode
penpath preview card.gcode -o card.png
penpath preview card.gcode -o red.png --layer stabilo_88_red
```

---

### `penpath suggest` — Five ways to draw a photo

Measures a photo and prints five ready-to-run `penpath convert` commands, best
first, each with a reason. With `--render` it also draws the five previews on
one sheet, next to the photo.

```bash
penpath suggest PHOTO [OPTIONS]
```

#### Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--render` | — | off | Also draw the previews on one sheet (about a minute). They are drawn at A5, so the lines are coarser than in the A4 commands |
| `--output PATH` | `-o` | `<photo>_suggestions.png` | PNG of the sheet; implies `--render` |
| `--json` | — | off | Print the measurements, notes and commands as JSON |
| `--no-models` | — | off | Don't look for the subject: works without the `ml` extra, with more general suggestions |
| `--no-download` | — | off | Don't download missing models; go on without them |

#### How it chooses

It measures how much of the photo is subject and how busy and dark the rest is,
skin, edges and straight lines, tones, colour, grain and size. From that it
takes the photo for one of five kinds, each with its own list of styles:

| Kind | Taken when | First suggestion |
|------|------------|------------------|
| person | the people model finds someone, and there is skin | `pen_and_ink` with light faces |
| subject | one clear subject that isn't surely a person | `flow_hatch`, faint background |
| building | many straight lines, mostly level and vertical, or no subject | `regions` |
| graphic | a few flat colours, like a logo | `contour` |
| scene | anything else | `regions`, or `flow_hatch` when the subject was not looked for |

A style appears at most twice. For a person or a subject, most commands remove or
fade the background unless it is calm and nearly white. All of them add noise removal, enlarging, lighter shadows or stretched tones only
when the photo needs them, and a note says so.

The order comes from written rules, not from a likeness score, which would
prefer dense drawings over better-looking ones. **Judge the sheet by eye.** The
kind can be wrong: people whose skin hardly shows count as "subject", and a grainy
photo is measured without looking for a subject.

Finding the subject uses both models of [`penpath cutout`](#penpath-cutout--remove-a-photos-background)
(about 355 MB, downloaded once, `ml` extra). Without them it still works and the
first note says what is missing.

#### Output

The commands go to stdout, with `#` in front of everything else, so the output can
be saved as a script. Progress and the sheet's path go to stderr. An unreadable
photo is exit 1.

#### Examples

```bash
penpath suggest photo.jpg
penpath suggest photo.jpg --no-models --json
```

In the desktop app: [*View > Suggest styles*](GUI.md#3-pick-a-style).

From Python: `penpath.core.suggest.suggest(path)`, `render_suggestions(advice, path)`.

---

### `penpath compare` — Compare PFM styles on one contact sheet

Draw every registered PFM and preset on one labelled-tile contact sheet so you
can pick a look before plotting. Thin CLI over
`penpath.core.render_contact_sheet()`: the image is downsampled, equalized and
simulated on 60 mm tiles; no SVG or G-code is written.

```bash
penpath compare INPUT -o OUTPUT [OPTIONS]
```

#### Arguments

| Argument | Description |
|----------|-------------|
| `INPUT` | Raster image (PNG, JPEG, TIFF or BMP) loaded with EXIF orientation |

#### Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--output PATH` | `-o` | — | Output sheet path (required, PNG) |
| `--dpi FLOAT` | — | `4.0` | Pixels per millimetre for tiles and captions |
| `--max-resolution INT` | — | `256` | Longest working-image side in pixels; larger images are downscaled, never enlarged |
| `--columns INT` | — | `4` | Tiles per row |
| `--paper-color COLOR` | — | `#FFFFFF` | Tile paper colour (hex or named CSS colour) |

`--dpi`, `--max-resolution` and `--columns` must be greater than zero (exit 2
otherwise, naming the flag); an unreadable image or empty catalog is exit 1.
There is no per-tile timeout: use the shell's `timeout` and keep
`--max-resolution` / `--dpi` small for a quick pass.

#### Entry list and dedupe

One tile per PFM and per preset of that PFM, sorted by `(pfm, preset)`; a preset
named `default` is skipped as the PFM default covers `sketch_lines:default`. The
catalog has 23 tiles. A failing entry shows `Type: message` instead of ink.

#### Output and stderr contract

**stdout is always empty.** stderr has one `Failed entry LABEL: Type: message`
line per failure, then the path, pixel size and entry count; a failed tile still
exits 0 so one PFM cannot hide the other styles:

```
Contact sheet saved to sheet.png (1008x2156 px, 23 entries)
```

#### Examples

```bash
penpath compare photo.jpg -o sheet.png
penpath compare photo.jpg -o quick.png --dpi 2 --max-resolution 64 --columns 3
penpath compare photo.jpg -o cream.png --paper-color "#FFFDD0"
# Bound a full run with the shell; stdout stays empty either way
timeout 180 penpath compare santa.jpg -o sheet.png --dpi 4 --max-resolution 256
```

---

### `penpath gcode` — SVG → G-code for a machine

Turn a reviewed SVG into machine G-code using a machine profile. `--profile` is
required — penpath never guesses the machine.

```bash
penpath gcode DRAWING_SVG --profile NAME [OPTIONS]
```

#### Arguments

| Argument | Description |
|----------|-------------|
| `DRAWING_SVG` | Reviewed SVG (penpath SVG or plain stroke SVG), in millimetres |

#### Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--profile NAME` | — | — | Machine profile name (required; see `penpath info profiles`) |
| `--output PATH` | `-o` | `<input>.gcode` | Output file, beside the input SVG |
| `--profiles PATH` | — | user config | Alternate user profiles YAML file for this run |
| `--margin MM` | — | profile value | Override the profile safety margin for this run in mm; `0` is allowed but not recommended on the Aquila |
| `--place NAME` | — | profile placement | Put the page at `center`, `front-right`, `front-left`, `back-right`, `back-left` or `origin`; mutually exclusive with `--at` |
| `--at X,Y` | — | — | Put the page lower-left at pen-space bed millimetres, e.g. `20,10`; mutually exclusive with `--place` |
| `--dry-run` | — | `false` | Write G-code to stdout; send every message to stderr |
| `--fit/--no-fit` | — | `--fit` | Fit a page or drawing past the usable area into it (default), with a warning on stderr; `--no-fit` keeps the strict error |
| `--frame` | — | `false` | Plot one closed rectangle around the page before the drawing |
| `--frame-margin MM` | — | `2` | Distance in mm from the page edge to the frame; `0` is the page edge. Needs `--frame` |
| `--frame-pen NAME` | — | first layer's pen | Pen name for the frame. Needs `--frame` |
| `--frame-pause` | — | `false` | Pause with `M0` after the frame to check the paper. Needs `--frame` |

Each Inkscape pen layer (`<g inkscape:groupmode="layer">`) becomes a G-code
layer in document order (the pens' drawing order); strokes in a layer are
nearest-neighbour sorted and empty layers are skipped. One pen-change block is
emitted before each used layer per `pen_change.mode`: `between` skips the first,
`each` covers every layer, `none` never changes. Pen name and layer/pen indices
are available through the placeholders below.

`--profiles PATH` replaces the default user file for one run and overrides a
built-in of the same name; see **Machine Profile Format** below. `--dry-run`
puts only G-code on stdout (no file is written) and every message on stderr;
otherwise stdout stays empty. `--margin MM` replaces the profile's safety
margin for this run before fitting; the header reports the overridden usable
area so `penpath preview` renders the same placement. The profile file is
never changed.

#### Placing the page on the bed

`--place NAME` puts the page at a named spot in the machine's usable area:
`center`, `front-right`, `front-left`, `back-right`, `back-left` or `origin`.
`--at X,Y` instead puts the page's lower-left corner at an exact pen-space bed
coordinate in millimetres. The two flags are mutually exclusive: giving both is
a usage error (exit 2) that names both, and a malformed `--at` value is also a
usage error (exit 2).

With neither flag the default is the profile's `bed.page.placement`:
`front-right` on the Aquila, `origin` on `generic` and `ramped`. A page that
does not fit is shifted the shortest way into the area with one stderr warning;
`--no-fit` instead makes it an exit-3 error naming the origin, valid range and
fix, and writes no file. A page shift can be followed by a drawing-fit warning.
Every successful run prints these two stderr lines, also under `--dry-run`:

```
Page placed at 33.650, 59.200 (bed 220x220)
Drawing placed at X 13.512..187.300, Y 10.000..181.400 mm
```

The second line is the pen-space bounding box of the emitted drawing at three
decimals, after fitting and excluding the frame. The stderr summary reports
layers, drawing length, pen-up travel and pen lifts measured from the emitted
(post-fit) strokes, plus an estimated time from the profile's feeds.

The first G-code line is a `penpath preview` header carrying the profile, page
size, placement, page origin, usable bounds and Z heights, e.g.
`; penpath gcode profile=aquila page=170.000x170.000 place=front-right page_origin=17.300x10.000 usable_x=10.000..187.300 usable_y=10.000..181.400 z_up=12.500 ...`.

#### Fitting an oversized page

By default a page past the usable area is fitted, not refused:
`penpath.core.fit_layers_to_drawable` reserves the per-side margin and ramp
lead-in, then shifts the drawing the shortest way that fits and scales it down
only if it is larger than the area. One stderr warning names the overshoot,
scale and shift:

```
Warning: drawing is 0.881 mm past the aquila usable area; fitted with scale 1.000 and shift (-0.881, 0.000) mm
```

The overshoot includes the ramp lead-in. Overruns of `FIT_TOLERANCE_MM = 0.05`
mm or less are float rounding and leave the drawing untouched. The warning is
never on stdout, and no file is written unless the whole document was built.

Pass `--no-fit` to keep the strict check: a point outside the usable area (the
drawable area minus `bed.margin_mm`) then fails with exit 3, naming its
coordinates, the per-axis overshoot and the fix:

```
Error: point (x=187.431, y=170.000) mm is outside the usable area X 10.000..187.300, Y 10.000..181.400 mm (drawable area minus a 10.000 mm margin); overshoot x=0.131 mm, y=0.000 mm Pass --fit (the default) or use a smaller --paper.
```

#### Drawing a frame first

`--frame` plots one closed rectangle before the drawing so paper position can
be checked. `penpath.core.frame_polyline` expands the page box by
`--frame-margin` on all sides, from `(-m, -m)` to `(W + m, H + m)`; `0` puts it
on the page edge. The rectangle starts 2 mm along its closing edge and returns
to that corner (the overlap is clamped to the shorter side).

Emission order: header/start block, the first layer's pen-change block when
`mode: each`, the frame with the same ramp and Z heights, then
`M0 Frame drawn: check paper position, then resume` if `--frame-pause`
was given, then the real layers. No `M25` is emitted. By default the frame uses
the first used pen with no extra change; `--frame-pen NAME` picks another, and
`pen_change.mode` decides the changes (`each` changes before the frame and
before layer 1; `between` and `none` leave mounting to the operator). The
summary counts the frame's cost but **Layers** stays the number of real SVG
layers.

The page plus frame margin plus ramp lead-in must fit the usable area: `--fit`
shifts or scales frame and drawing together under one warning starting
`Warning: drawing and frame are ...`, while `--no-fit` makes a frame point past
the area an exit-3 error. The frame is ink, so `penpath preview card.gcode`
shows it and `--layer <frame pen>` filters to it; `convert` does not draw it.

#### Ramped landing

With `pen.ramp_mm`, `z_touch` and `z_hover`, each stroke gains a lead-in of
`lead_in_mm = ramp_mm * (z_hover - z_touch) / (z_touch - z_down)` and an equal
lead-out. Z falls from `z_hover` to `z_down` over `lead_in_mm + ramp_mm` and
rises the same way, so the pen lands and lifts **while moving** with no ink dot
at the start. The pen reaches `z_touch` exactly at the stroke's first point and
leaves the paper at its last, so ink covers the stroke and nothing more; a
stroke shorter than two `ramp_mm` presses down over half its length instead.
The lead-in/out are above the paper and are not inked in previews
(the simulator clips at `z_touch`), so the PNG still matches the reviewed SVG.
G-code uses nozzle coordinates (`nozzle = pen - bed.pen_offset_mm`) and every
emitted point, lead-in/out included, is checked against the usable area.
Without `ramp_mm` the plain travel → down → draw → up stroke is unchanged.
`z_touch` must be above `z_down` and `z_hover` not below `z_touch`.

Exit codes: **2** for a missing/unknown `--profile` (message lists available
profiles), both `--place` and `--at`, a bad `--at`, a negative `--frame-margin`,
or a frame option without `--frame`; **3** for a bad profile file, a page or
drawing that cannot be fitted, or (with `--no-fit`) a point outside the usable
area; 1 for other file errors.

#### Examples

```bash
penpath gcode card.svg --profile generic -o card.gcode   # default: card.gcode
penpath gcode card.svg --profile generic --dry-run > card.gcode
penpath gcode card.svg --profile my_plotter --profiles ./profiles.yaml

# Aquila: page against the usable corner, ramped landings, touch-spot changes
penpath gcode card.svg --profile aquila -o card.gcode
penpath gcode card.svg --profile aquila --no-fit          # strict exit-3 error

# Place the page by name or exact lower-left corner
penpath gcode card.svg --profile aquila --place center -o centred.gcode
penpath gcode card.svg --profile aquila --at 20,20 -o corner.gcode

# Check the paper first: a 2 mm frame and pause, with another pen on the edge
penpath gcode card.svg --profile aquila --place center --frame --frame-pause -o card.gcode
penpath preview card.gcode -o framed.png
penpath gcode card.svg --profile aquila --place center --frame --frame-pen stabilo_88_red \
  --frame-margin 0 -o red_frame.gcode
```

The complete operator workflow and checklist for the Aquila, with the
reference-versus-penpath equivalence check, are in
[docs/AQUILA.md](AQUILA.md).

---

### `penpath machine` — Set up your own machine

Makes a [machine profile](#machine-profile-format) from answers to a few
questions, for a 3D printer with a pen holder, a pen plotter or a V-plotter.
[MACHINES.md](MACHINES.md) is the guide.

```bash
penpath machine new [--set KEY=VALUE]... [--as NAME] [--report FILE]
penpath machine edit NAME [--set KEY=VALUE]... [--force] [--report FILE]
penpath machine questions [--type TYPE] [--set KEY=VALUE]... [--json]
penpath machine test NAME [--lifted] [--size WIDTHxHEIGHT] [-o FILE]
penpath machine offset NAME TEST.gcode [--nozzle X,Y] [--force]
```

- **`new`** asks step by step. With every needed answer given as `--set`, it
  asks nothing. Without a terminal (scripts, AI agents) a missing answer is an
  error that names it. It never replaces a profile you already have.
- **`edit`** asks again with your answers in brackets, or changes only the
  `--set` ones. Another firmware needs other commands and servo positions, so
  those answers are dropped and asked again. The profile is made again from the
  answers: if you changed the file by hand, it asks first, or needs `--force`
  without a terminal. The type and the name can't be changed.
- **`--report FILE`** (`new`, `edit`) takes answers from what the machine says
  about itself: its answer to `M115` (Marlin, Klipper) or `$$` (GRBL, FluidNC).
  `-` lets you paste it, or reads a pipe. It prints what it took and what it left
  out, and `--set` wins over it. See
  [Set up your machine](MACHINES.md#set-up-your-machine).
- **`questions`** lists the questions that apply to the answers so far, with
  their keys, defaults and how to find the answer. Answers decide which
  questions and defaults follow (`type`, `firmware`, `origin`, `homes`, `lift`,
  `motor_distance`), so ask again after giving those.
- **`test`** writes G-code to check any machine profile except a laser's:
  `NAME_test.gcode` draws a frame, a square with both diagonals, a cross and an
  arrow with "UP" in the middle of the drawing area (100 x 100 mm, or what
  fits). With `--lifted` the head only goes round the whole area with the pen
  up (`NAME_lifted.gcode`); do that first. It replaces an existing file.
- **`offset`** measures where a 3D printer's pen is, seen from the nozzle, and
  saves it as `pen_offset`. Give it the test you plotted and what X and Y the
  printer shows with the nozzle over the middle of the drawn cross; it asks when
  you leave out `--nozzle`. For a profile not made with `machine new` it prints
  the value to write. See
  [Test the machine](MACHINES.md#test-the-machine).

| Answer | Written as |
|--------|------------|
| size (`bed`, `area`) | `220x220` |
| point (`pen_offset`) | `-20,-30` |
| yes or no | `yes`, `no` |
| G-code (`..._code`) | the command; `\n` between lines |

Machines are saved as `machines/NAME.yaml` in penpath's config folder, one file
each: the `answers`, the `defaults` used for the rest, and the `profile`. While
`pen_offset` or another fact about the machine is still a default,
`penpath gcode` says so.

```bash
penpath machine new --set type=printer --set firmware=marlin --set bed=220x220 --as my_printer
penpath machine edit my_printer --set pen_offset=-22.7,-28.6
penpath machine questions --type vplotter --json
penpath machine test my_printer --lifted
penpath machine test my_printer --size 120x100 -o test.gcode
penpath machine offset my_printer test.gcode --nozzle 116.3,64.4
```

---

### `penpath evaluate` — Score likeness and machine cost

Simulate the SVG at the chosen resolution, crop it to the recorded image
placement and compare with the original. `likeness` is greyscale SSIM over the
whole page (a near-blank plot can score well on a mostly-white source);
`masked_likeness` averages SSIM over the source's ink pixels only, so a blank
plot cannot cheat by agreeing with paper; `edge_likeness` compares Sobel
gradients. All three use the same 256x256 crop and blur sigma 1.5.
`tone_likeness` is `1 - mean |plot - original|` of the grey values after a
2 mm blur on the page, so each area is judged by how dark it reads from a
normal viewing distance. SSIM normalises brightness and contrast away, so it
can reward light tones left as blank paper or mid tones drawn too dark; the
tone score catches both but is blind to structure. Read them together. Machine cost
(drawing length, pen-up travel, pen lifts, short segments, stroke count) and ink
coverage are reported per pen layer and in total; coverage is the share of the
whole page inked by pen-down strokes, so per-layer shares may overlap.

```bash
penpath evaluate IMAGE DRAWING_SVG [OPTIONS]
```

#### Arguments

| Argument | Description |
|----------|-------------|
| `IMAGE` | Original source image |
| `DRAWING_SVG` | SVG to evaluate (penpath SVG or plain stroke SVG) |

#### Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--json` | — | `false` | Print only JSON on stdout (for scripts/agents) |
| `--dpi FLOAT` | — | `96` | Resolution in **real dots per inch**, converted with `/25.4` |
| `--px-per-mm FLOAT` | — | `96/25.4` | Resolution in **pixels per millimetre**, shared by simulation and likeness |
| `--force` | — | `false` | Evaluate even if the simulation exceeds 40 MP (bypasses only the pixel budget) |
| `--paper-color COLOR` | — | `#FFFFFF` | Paper background colour |
| `--layer LABEL` | — | all | Only evaluate this pen layer |
| `--coverage-warn PCT` | — | `50` | Warn on stderr when a layer covers more than this percentage of the page; `0` disables the warning; value must be `>= 0` |

`--dpi` and `--px-per-mm` are mutually exclusive (exit 2 naming both); each
must be finite and greater than zero, including with `--force`. The default 96
DPI equals 96/25.4 px/mm. The 40 MP budget is checked before any allocation, so
an over-limit request writes no JSON and reports:

```
Error: Render too large: renders 148000x210000 px (31080.0 MP), above the 40 MP limit. Lower --px-per-mm (or --dpi) or pass --force.
```

`--force` skips only that check. SVGs without placement metadata are fitted to
the page keeping their aspect ratio, as in
`penpath.core.svg_parse.get_image_placement`.

In the human table, `Layer` is the stroke hex and `Pen` the Inkscape layer name
(`inkscape:label`, or its id); a colour with no layer shows its hex, and
`TOTAL` has no pen. A layer above `--coverage-warn` adds one stderr warning
naming it and suggesting `--background-threshold` and `--saturation`; it
changes neither exit code nor result and also appears in `--json` mode.

With `--json`, stdout contains only a single object (safe to pipe to `jq`):

```json
{
  "likeness": 0.82,
  "masked_likeness": 0.41,
  "edge_likeness": 0.74,
  "tone_likeness": 0.91,
  "machine_cost": {
    "per_layer": {
      "#8CCFE8": {
        "drawing_length_mm": 123.4,
        "ink_coverage_pct": 12.3,
        "pen": "stabilo_88_light_blue"
      },
      "#000000": {
        "drawing_length_mm": 45.6,
        "ink_coverage_pct": 4.5,
        "pen": "stabilo_88_black"
      }
    },
    "total": {"drawing_length_mm": 169.0, "ink_coverage_pct": 16.8}
  }
}
```

The human table shows `SSIM (whole page)`, `SSIM (ink only)`, `Edge SSIM` and `Tone`.
The ink-only mask uses pixels over 10.0 CIE76 Lab units from the source paper
colour at 256x256 (`penpath.core.background_mask`), using the source paper even
when `--paper-color` changes the plot; a source with no ink scores 0.0. Edge SSIM
normalises both maps by one shared maximum, and is 1.0 when both are zero.
These scores, and `Tone`, are diagnostics, not pass/fail gates. `Tone` is
simulated at a resolution where the thinnest pen is at least 4 px wide (10
px/mm for a 0.4 mm pen, within the 40 MP budget), because whole-pixel line
widths at 96 DPI would make the plot look darker than it is; it is then
compared at no more than 1024 px on the long side.

`penpath.core.svg_parse.get_layer_pen_names` maps a normalised `#RRGGBB` colour
to the first Inkscape layer using it, falling back to the hex.

#### Examples

```bash
penpath evaluate photo.jpg plot.svg
penpath evaluate photo.jpg plot.svg --json | jq '.likeness, .masked_likeness, .edge_likeness, .tone_likeness'
penpath evaluate photo.jpg plot.svg --px-per-mm 5 --layer fine
penpath evaluate photo.jpg plot.svg --coverage-warn 0
```

---

### `penpath info` — Show Presets & Capabilities

```bash
penpath info [SUBCOMMAND] [OPTIONS]
```

#### Subcommands

| Subcommand | Description |
|------------|-------------|
| `pens` | List built-in pen presets |
| `palettes` | List built-in palettes and their pens in drawing order |
| `papers` | List built-in paper presets |
| `pfms` | List registered PFMs with a one-line description and their canonical preset ids |
| `pfm NAME` | Show one registered PFM's description, preset ids, settings, defaults and help |
| `profiles` | List built-in and user machine profiles (source, description, bed size, feeds) |
| `filters` | List available filters with parameters |
| `image PATH` | Show image info (size, mode, EXIF, DPI, planned working resolution) |
| `palette-match PATH` | Show which palette pens raw colour separation picks and each pen's pixel share |
| `config` | Show resolved config (config + project + defaults) |

#### Options

| Option | Description |
|--------|-------------|
| `--format json\|yaml\|table` | Output format (default: table) |
| `--config PATH` (`-c`) | Config file path; sets the default paper and pen used for the planned working resolution |

Every `info` subcommand writes stdout: a rich table by default (colours off on
non-TTY) or one document with `--format json` / `--format yaml`. `info profiles
--format json` gives a `profiles` array with `name`, `source`, `description`,
`bed_width_mm`, `bed_height_mm`, `margin_mm`, `travel_mm_s`, `draw_mm_s` and
`z_mm_s` (Z falls back to travel). `margin_mm` is the raw scalar or
`[top, right, bottom, left]` list; the table shows `10` or `10/5/10/5`.

`penpath info palettes` gives each palette's pens an `order` column in drawing
order (light first, near-black last) from `penpath.core.order_pens_for_drawing`;
definition order still governs separation.

`penpath info pfms` prints one row per PFM with **Name**, **Description** and
**Preset ids** (canonical `PFM:PRESET` ids); settings are in `info pfm NAME`.

`--format json` / `yaml` keep the script-facing keys: an `available_pfms` array
with `name`, `description`, `settings_model`, `default_settings`, `presets` and
`preset_ids`, plus top-level `presets` and `preset_ids`, all canonical qualified
ids. This is the source of truth for `--pfm`:

```bash
penpath info pfms --format json | python -c 'import json,sys; print([p["name"] for p in json.load(sys.stdin)["available_pfms"]])'
```

#### `penpath info pfm NAME`

```bash
penpath info pfm NAME [OPTIONS]
```

`NAME` is a registered PFM name such as `sketch_lines`, **not** a preset id. The
table shows the description, canonical preset ids and every settings field with
**Setting**, **Default** (`None` for null, `-` for required) and **Help** (from
the settings model). An unknown name is a click error listing the available
PFMs.

`--format json` and `--format yaml` return one object with `name`,
`description`, `presets` (canonical ids) and a `settings` array whose rows have
`name`, `default` and `help`.

```bash
penpath info pfm sketch_lines
penpath info pfm contour --format json
```

#### `penpath info profile NAME`

```bash
penpath info profile NAME [--as NEW_NAME] [--save]
```

Prints machine profile `NAME` (built-in or user) as a `profiles.yaml` entry
named `NEW_NAME` (default `NAME`), ready to edit. Built-in profiles keep their
file's comments; a user profile is written from its validated values. An
unknown name is an error listing the available profiles.

`--save` appends the entry to your user profiles file instead of printing it
(creating the config folder and file if needed) and prints the path; the file
is written as UTF-8 with LF line endings, so it also works on Windows
(PowerShell's `>>` writes UTF-16 and breaks the YAML). See [MACHINES.md](MACHINES.md).

```bash
penpath info profile marlin_pen --as my_printer --save
```

#### `penpath info palette-match`

```bash
penpath info palette-match IMAGE_PATH [OPTIONS]
```

Measures the **raw, pre-drawing** colour separation: the same `separate_palette`
as `convert`, counting pixels each pen's layer inks (below 255). No filters,
masking, equalization or saturation is applied and nothing is drawn. With
`--palette-split mix` (default) a pixel can be inked by up to three pens, so
the rows can add up to more than 100 %. With `nearest`, regions under 8 px are
dropped by separation and count as unassigned with paper pixels.
Percentages are of all image pixels; unused pens are kept at zero.

| Option | Default | Description |
|--------|---------|-------------|
| `--palette NAME\|LIST` | `stabilo_88` | Built-in palette name or inline `name=width,#hex;...` (same parser as `convert --palette`) |
| `--palette-split mix\|nearest` | `mix` | Split method, as `convert --palette-split` |
| `--format json\|yaml\|table` | `table` | Output format; table columns are Order, Pen name, Colour, Pixels, Percent and end with an unassigned row |

JSON and YAML contain `path`, `palette`, `split`, `width`, `height`, `rows` (`order`,
`name`, `color`, `pixels`, full-precision `percent`) in drawing order, plus
`unassigned_pixels` and `unassigned_percent`; table percentages are rounded to
one decimal. An invalid palette is exit 2, an unreadable image exit 1.

#### Examples

```bash
penpath info pens
penpath info palettes
penpath info pfms
penpath info pfms --format json
penpath info pfm sketch_lines
penpath info profiles
penpath info filters
penpath info image photo.jpg
penpath info palette-match photo.jpg
penpath info palette-match photo.jpg --palette "red=0.4,#FF0000;blue=0.4,#0000FF"
penpath info config --project project.yaml
```

---

### `penpath config` — Manage User Config

```bash
penpath config [SUBCOMMAND] [OPTIONS]
```

#### Subcommands

| Subcommand | Description |
|------------|-------------|
| `show` | Print current config (merged with defaults) |
| `edit` | Open config in `$VISUAL`/`$EDITOR` (arguments allowed, e.g. `code --wait`; creates if missing) |
| `init` | Create default config file |
| `path` | Print the path to the user config file |

#### Options

| Option | Commands | Description |
|--------|----------|-------------|
| `--path PATH` | `show`, `edit`, `init` | Path to config file (default: the path printed by `penpath config path`) |
| `-f`, `--force` | `init` | Overwrite an existing config file without the confirmation prompt |

#### Config Keys

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `default_paper` | string | `a4` | Paper preset for `convert` |
| `default_pen` | string | `fine` | Pen preset for `convert` |
| `output_dir` | string | `.` | Default output directory |

#### Examples

```bash
penpath config show
penpath config init
penpath config edit
penpath config path
```

---

## Project File Format (`project.yaml`)

```yaml
# penpath project file
version: 1

style: outline               # saved look: sketch or outline (optional)

image:
  path: "photo.jpg"            # relative to the folder you run penpath in
  auto_orient: true
  upscale: null                # auto or always: enlarge a small photo 4x first (ml extra)
  remove_background: null      # people or any: cut the subject out first (ml extra)
  auto_equalize: true          # linear levels normalization before drawing (default)
  background: true             # mask paper before separation (palette default)
  background_threshold: 10.0   # CIE Lab ΔE treated as paper
  background_method: local     # local paper field, or global single colour
  key_layer: null              # final black edge layer (palette on, single pen off)
  saturation: 1.0              # Lab chroma multiplier (0-3; 1.0 = off)
  palette_adapt: false         # choose the multiplier from image and palette
  palette_split: mix           # mix (inks blend) or nearest (one pen per pixel)
  background_density: 1.0      # (0.2, 1]: fewer lines in the background (hatch styles)
  background_subject: any      # any | people | mask file, for the background_* keys
  background_pfm: null         # PFM[:PRESET] for the background (null = main style)
  background_gap: 0.0          # mm of blank paper between subject and background
  subject_outline: false       # draw the subject's silhouette with the main pen
  filters:
    steps:
      - name: grayscale
        kwargs: {method: luminance}
      - name: posterize
        kwargs: {levels: 4, dither: floyd_steinberg}
      - name: gaussian_blur
        kwargs: {radius: 1.0}

pfm:
  pfm_type: sketch_lines
  settings:
    line_density: 0.3
    max_fill: 80.0
    min_length: 2.0
    max_length: 40.0
    seed: null

pen:
  name: fine
  width_mm: 0.3
  color: "#000000"

# Optional, with `pen` only: the background (image.background_subject) in its own pen and layer
# background_pen:
#   name: grey
#   width_mm: 0.3
#   color: "#8a8a8a"

# Optional, with `pen` only: parts of the photo near a pen's colour in that pen and layer
# colour_pens:
#   - pen:
#       name: red
#       width_mm: 0.4
#       color: "#E4002B"
#     min_chroma: 25   # also: hue, width, min_saturation, min_area, protect_skin, mask

# Optional, with `pen` only: parts of the photo drawn their own way. The first layer that
# covers a point draws it; what no layer covers uses `pfm` below. Not with `background_pen`,
# the `image.background_*` region options, `image.subject_outline` or `image.skin`.
# layers:
#   - name: sky
#     masks: [sky.png, clouds.png]   # white = in the layer; or people / any (cut-out model)
#     blank: true                    # leave it as paper
#   - name: tree
#     masks: [tree.png]
#     pfm: flow_hatch:single         # PFM[:PRESET], or pfm_type and settings as in `pfm`
#     density: 0.6                   # [0.2, 1]: fewer lines (hatch styles)
#     pen: "0.5,#2E7D32"             # preset, WIDTH[,COLOR], or settings as in `pen`; its own
#                                    # pen layer, shared by layers with the same pen

# Instead of `pen`, use a built-in palette:
# palette: stabilo_88
# Or an explicit ordered list of pens (colour assignment; drawing is light → dark):
# pens:
#   - name: my_red
#     width_mm: 0.4
#     color: "#E4002B"
#   - name: my_blue
#     width_mm: 0.4
#     color: "#1B4C9E"

paper:
  name: a4
  width_mm: 210
  height_mm: 297
  margin_mm: 10                # or four per-side margins: [top, right, bottom, left]
  fit: fit                     # fit, fill or none (default: fit)

output_path: "plot.svg"
```

`pen:`, `palette:` and `pens:` are mutually exclusive (a file setting more than
one fails to load). `save_yaml` writes a built-in palette as `palette:` and an
explicit list as `pens:`. `image.auto_equalize` defaults to `true`, so older
YAML loads with normalization on; set it to `false` for original tones, or use
`--auto-equalize` / `--no-auto-equalize` for one run.

Background keys under `image:`: `background: true|false` forces masking,
`background_threshold: 10.0` sets the Lab cut-off and
`background_method: local|global` chooses the estimate. Leaving `background`
out follows the mode (on for `palette:`/`pens:`, off for a single `pen:`); old
files load as `local`, and an unset `background` is omitted by `save_yaml`.
The four `--background*` flags override the file for one run and
`--no-background` wins.

`image.key_layer` is tri-state: `true`/`false` force the final black edge layer
on/off, while `null` (or omitted) follows the mode (palette on, single pen off).
Old files load as `null`; `save_yaml` writes `key_layer: true|false|null`.
`--key-layer` / `--no-key-layer` override it for one run. `image.outline_method`
(`canny`, the default, or `fdog`) picks the edge detector; `--outline-method`
overrides it.

Paper keys are `width_mm`, `height_mm`, `margin_mm` and `fit`: a scalar margin
covers all sides, a four-item list is `[top, right, bottom, left]`, and `fit`
is `fit`/`fill`/`none` (default `fit`). `--paper`, `--margin` and `--fit`
override them, with `--margin` winning over margins in `--paper`.

`style: sketch|outline` is optional; an old file without it runs the
default path. Its values are resolved into `pfm.settings`, so saved `pfm:`
settings win on load and an `outline` look still adds the edge pass. `--style`
replaces the file's look and settings for that run, and `-s` overrides
individual keys.

```yaml
image:
  path: "photo.jpg"
  filters:
    steps: []
  dpi: 300
  background: false
  background_threshold: 4.5
  background_method: local
  saturation: 2.0
  palette_adapt: false
```

The chroma keys are under `image:` too: `saturation: 2.0` is a manual multiplier
in [0, 3] (default `1.0`), and `palette_adapt: true` chooses it from the image
and palette. Old files load as `1.0`/`false` unchanged. `--saturation` overrides
the file and disables adaptation; `--palette-adapt` overrides the manual factor.
Both are no-ops for a single pen.

The `pfm` block selects the algorithm by `pfm_type`; the `settings` shape is
that algorithm's settings model. Sketch Squares round-trips as:

```yaml
pfm:
  pfm_type: sketch_squares
  settings:
    grid_angle: 0.0
    line_density: 0.75
    seed: 42
```

**Minimal Example**:
```yaml
version: 1
image:
  path: "photo.jpg"
  filters: {}
pfm:
  pfm_type: sketch_lines
pen: {name: fine, width_mm: 0.3}
paper: {name: a4, width_mm: 210, height_mm: 297}
output_path: "plot.svg"
```

---

## Config File Format (`config.toml`)

```toml
# penpath user config
default_paper = "a4"
default_pen = "fine"
output_dir = "."

# Custom pens (optional)
[pens.my_pen]
width = 0.4
color = "#000000"
opacity = 1.0

# Custom papers (optional)
[papers.my_paper]
width = 300.0
height = 200.0
margin = 15.0
```

---

## Machine Profile Format

A machine profile in `profiles.yaml` holds every value `penpath gcode` needs to drive a plotter:
bed geometry, feed rates, pen heights, verbatim G-code blocks and pen-change
steps. Machine values live in the profile, never in penpath's code. Paper size,
pen colours and pen widths stay in the reviewed SVG.

### Where profiles live

- **Built-in**: one YAML file per machine in `src/penpath/presets/profiles/`;
  the profile name is the file name. `marlin_pen` (a 3D printer with a pen
  holder: Z lift, landing ramp, a pause to set each pen), `servo` (servo or
  solenoid lift with `up_code`/`down_code`), `generic` (plain Z-lift plotter),
  `aquila` (a tested `marlin_pen` with measured numbers), `laser_grbl` (a
  GRBL diode laser, one beam power per pen; untested on hardware, see
  [LASER.md](LASER.md)) and `vplotter` (a pen hung from two cords; untested on
  hardware) ship today. Set up your own machine with
  [MACHINES.md](MACHINES.md).
- **User**: `profiles.yaml` in penpath's config folder:
  `$XDG_CONFIG_HOME/penpath/profiles.yaml` or
  `~/.config/penpath/profiles.yaml` on Linux; `$XDG_CONFIG_HOME/penpath/profiles.yaml`
  or `~/Library/Application Support/penpath/profiles.yaml` on macOS;
  `%XDG_CONFIG_HOME%\penpath\profiles.yaml` or
  `%LOCALAPPDATA%\penpath\profiles.yaml` on Windows. One file holds several
  machines as a mapping; a user profile **overrides** a built-in of the same
  name.
- **Machines**: one file each in the `machines` folder beside `profiles.yaml`,
  written by [`penpath machine`](#penpath-machine--set-up-your-own-machine). The
  same name in `profiles.yaml` and in `machines` is an error. `--profiles FILE`
  uses only that file and the built-ins.

`penpath info profiles` lists them all with their source, description, bed size and
feeds; `penpath gcode` reads them through `--profile` and `--profiles`.
`penpath info profile NAME --as NEW_NAME --save` appends a profile entry to
your user profiles file for editing by hand; without `--save` it prints the
entry to stdout. Built-ins keep their comments.

### Complete example

This profile is complete and loads unchanged. Save it in your user profiles
file under a name (see below), or as a built-in file with the same body minus
the outer name.

```yaml
version: 1
name: my_plotter
description: Example machine with a Z-lifted pen and an offset toolhead

bed:
  size_mm: [220.0, 220.0]              # physical bed, X and Y in mm
  pen_offset_mm: [-22.7, -28.6]        # pen relative to the nozzle
  nozzle_range_mm: [[0.0, 220.0], [0.0, 220.0]]  # where the nozzle may go
  margin_mm: 2.0                       # keep the drawing this far from the edge
  page:
    placement: reachable_corner        # fixed | reachable_corner
    origin_mm: [0.0, 0.0]              # pen-space page origin (fixed only)
  invert_y: true                       # machine Y grows up, SVG Y grows down

feed:
  travel_mm_s: 100.0                   # G0 speed
  draw_mm_s: 25.0                      # G1 speed
  z_mm_s: 10.0                         # Z speed (optional, defaults to travel)

pen:
  z_up: 12.5                           # Z that lifts the pen
  z_down: 9.0                          # Z that lowers the pen
  z_touch: 10.0                        # Z where the pen touches the paper
  z_hover: 10.5                        # Z just above the paper before landing
  ramp_mm: 1.5                         # landing/lift distance (optional)
  touch_xy_mm: [190.0, 12.0]           # pen-space spot where the pen is set
  up_code: null                        # servo/solenoid lift: command instead of z_up
  down_code: null                      # ... and instead of z_down (set both or neither)

gcode:
  comment_prefix: ";"
  start: |
    G21
    G90
    G28
  end: |
    M2
  layer_start: "; layer {layer_index}/{layer_count}, pen {pen} ({pen_index}/{pen_count})"
  layer_end: ""

pen_change:
  mode: each                           # between | each | none
  steps:
    - {z: up, feed: z}
    - {xy: touch, feed: travel}
    - {raw: "M300 S1000 P300"}
    - {message: "Change to {pen} ({pen_index}/{pen_count})"}
    - {pause: "Press the knob"}
```

To use it in a user file, indent the block under `my_plotter:`; `name:` must
match. Unknown keys are rejected. `version` must be `1`; `name` must be omitted
or match the file/mapping key. Required sections are `bed` (with `size_mm`),
`feed` (`travel_mm_s`, `draw_mm_s`) and `pen` (`z_up`, `z_down`); the rest is
optional. `generic.yaml` is a smaller, complete profile.

### Profile fields

| Key | Meaning |
|-----|---------|
| `description` | Text shown by `penpath info profiles`. |
| `bed.size_mm` | Physical bed `[X, Y]` in millimetres; both must be positive. |
| `bed.pen_offset_mm` | Pen position relative to the nozzle; the emitted G-code uses `nozzle = pen - offset`. Defaults to `[0, 0]`. |
| `bed.nozzle_range_mm` | Optional `[[xmin, xmax], [ymin, ymax]]` for where the nozzle may travel. The drawable area is this range shifted by the pen offset and clipped to the bed; without it the bed itself is drawable. |
| `bed.margin_mm` | Safety margin inside the drawable area: one non-negative number for all four sides, or `[top, right, bottom, left]` (four non-negative numbers). In pen space top is the back/max Y, right is max X, bottom is the front/min Y and left is min X. Defaults to `0`. The drawable area inset by these margins is the **usable area**, used by fitting, `reachable_corner` placement, the strict point check and the G-code header. |
| `bed.page.placement` | `fixed` puts the page bottom-left at `origin_mm`; `reachable_corner` puts the page bottom-right at the usable area's front-right corner. |
| `bed.page.origin_mm` | Pen-space page origin used with `placement: fixed`. |
| `bed.invert_y` | `true` when machine Y grows up while SVG Y grows down. Defaults to `true`. |
| `feed.travel_mm_s` / `feed.draw_mm_s` | G0 / G1 speed in mm per second; both must be positive. |
| `feed.z_mm_s` | Z speed; falls back to `travel_mm_s` when omitted. |
| `pen.z_up` / `pen.z_down` | Pen-up and pen-down Z for a pen on a Z axis (a 3D printer with a pen holder, a Z-lift plotter); `z_down` must be lower than `z_up`. Not needed when `up_code`/`down_code` are set. |
| `pen.z_touch` / `pen.z_hover` | Optional Z heights between down and up, used by the landing ramp and the pen change. |
| `pen.ramp_mm` | Optional landing/lift distance; requires both `z_touch` and `z_hover`. |
| `pen.touch_xy_mm` | Optional pen-space point where the pen is set during a pen change. |
| `pen.up_code` / `pen.down_code` | Commands that raise and lower the pen on machines with a servo or solenoid lift (for example `M3 S30` / `M3 S90` on a GRBL plotter, or `M280 P0 S90` on Marlin), set together instead of the Z heights. Add a dwell such as `G4 P0.15` so the servo settles. Placeholders work. Every pen up and down, taps and pen-change steps `z: up` / `z: down` use them; the G-code writes a `; penpath pen up` / `down` comment before each so `penpath preview` can follow the pen. `ramp_mm` needs a Z lift. |
| `gcode.comment_prefix` | Comment prefix, `";"` by default. |
| `gcode.pause_code` | Command that stops the job until you resume it, for `pause` steps and `--frame-pause`. `{message}` becomes the text to show. Default `M0 {message}` (Marlin). GRBL and FluidNC reject text after `M0`: use `M0`. Klipper has no `M0`: use `PAUSE`, or `PAUSE_BASE` when your `PAUSE` macro parks the head (Mainsail's and Fluidd's do). |
| `gcode.start` / `gcode.end` | Verbatim G-code written once at the top / bottom of the file. |
| `gcode.layer_start` / `gcode.layer_end` | Verbatim G-code written before / after each layer's strokes. |
| `pen_change.mode` | `each` changes before every used layer including the first; `between` skips the first; `none` never changes. Layers with no strokes are not used layers. |
| `laser.s_max` | Laser profiles only: the `S` value for full power (GRBL `$30`), a positive integer; default `1000`. |
| `laser.power_pct` | Laser profiles only: `[lightest, darkest]` beam power in percent of `s_max` (each above 0 and at most 100). Each layer burns between the two by its pen colour's lightness: black at `darkest`, white at `lightest`, an unknown colour at `darkest`. A power that rounds to `S0` is rejected. |
| `laser.pens` | Laser profiles only: optional entries by layer (pen) name with `power_pct` and/or `draw_mm_s`, replacing the colour rule and `feed.draw_mm_s` for that layer. A laser profile needs `pen.up_code` (beam off) and a `pen.down_code` with `{power}`, and must not have Z heights or `z` pen-change steps. See [LASER.md](LASER.md). |
| `vplotter.left_motor_mm`, `vplotter.right_motor_mm` | V-plotter profiles only: `[x, y]` where each cord leaves its motor, in bed coordinates (may lie outside the bed). |
| `vplotter.segment_mm` | V-plotter profiles only: longest straight piece written, in mm; default `5`. |
| `vplotter.cord_tension` | V-plotter profiles only: `[least, most]` pull on each cord over the whole usable area, in gondola weights; default `[0.2, 1.5]`. A profile outside it is refused. Needs `pen.up_code`/`pen.down_code`. See [MACHINES.md](MACHINES.md#v-plotters). |
| `pen_change.steps` | Ordered steps of one pen change. Each step has exactly one action: `z` (`up`, `down`, `touch`, `hover` or a number), `xy` (`touch` or `[x, y]`), `raw` (one verbatim G-code line), `message` (`M117`) or `pause` (`gcode.pause_code`, optionally with text). An optional `feed: travel\|draw\|z` selects the feed for `z` and `xy` moves: without it the move is `G0`, with it the move is `G1` at the profile's feed in mm/min. `z: touch\|hover` and `xy: touch` need the matching `pen` fields in the profile. |

### Placeholders

`{pen}`, `{pen_index}`, `{pen_count}`, `{layer_index}` and `{layer_count}`
work in every `pen_change` text (`raw`, `message`, `pause`) and in all `gcode`
code blocks (`start`, `end`, `layer_start`, `layer_end`). Code blocks also
accept the profile's own scalars: `{z_up}`, `{z_down}`, `{z_touch}`,
`{z_hover}`, `{feed_travel}`, `{feed_draw}`, `{feed_z}`, `{ramp_mm}` and
`{lead_in_mm}`. A profile with a `laser` section adds, per layer, `{power}`
(the `S` value), `{power_pct}` and `{s_max}`, also in `pen.up_code` /
`pen.down_code`, and its `{feed_draw}` is the layer's own speed; using them
without a `laser` section is a profile error.

There are **no coordinate placeholders**: code blocks are verbatim machine-space
G-code, so coordinates are literal numbers. Penpath-managed coordinates come
from the profile's pen-space fields.

### Coordinates: pen space vs machine space

- **SVG page**: millimetres, origin top-left, Y down.
- **Pen space**: millimetres, bed front-left origin, X right and Y towards the
  back. `bed.page.origin_mm` and `pen.touch_xy_mm` are pen space.
- **Machine space**: nozzle coordinates used by G-code, with
  `nozzle = pen - bed.pen_offset_mm`; coordinates in verbatim `gcode` blocks
  are already machine space.

With `placement: fixed`, the page's bottom-left corner sits at
`bed.page.origin_mm`. With `placement: reachable_corner`, the page's
bottom-right corner sits at the usable area's front-right corner
(`x = usable_x_max - page_width`, `y = usable_y_min`). Stroke points map as:

```
X_pen = page_origin_x + x_svg
Y_pen = page_origin_y + page_height - y_svg   # invert_y: true
Y_pen = page_origin_y + y_svg                 # invert_y: false
```

In the example, offset `[-22.7, -28.6]` on a 220 x 220 mm bed gives a drawable
area X 0..197.3, Y 0..191.4 mm. Aquila's `bed.margin_mm: 10` makes its usable
area X 10..187.3, Y 10..181.4 mm, so a 170 x 170 mm page lands at pen
(17.3, 10.0); its touch spot (190, 12) is in the margin and is not checked.
Coordinates use three decimals; a point outside the usable area fails the run.

---

## Pen Presets (Built-in)

| Name | Width (mm) | Color | Description |
|------|------------|-------|-------------|
| `fine` | 0.3 | Black | General purpose (default) |
| `medium` | 0.5 | Black | Standard lines |
| `bold` | 0.8 | Black | Bold strokes |
| `extra_fine` | 0.2 | Black | Very fine detail |
| `brush` | 1.0 | Black | Broad brush strokes |
| `red_fine` | 0.3 | Red | Red accent |
| `blue_fine` | 0.3 | Blue | Blue accent |
| `green_fine` | 0.3 | Green | Green accent |

**Inline Format**: `WIDTH[,COLOR[,TYPE]]` (`0.4`, `0.4,#FF6600`,
`0.4,#000000,fineliner`). Colour defaults to `#000000`, type to `rollerball`;
types are `ballpoint`, `fineliner`, `fountain`, `brush`, `marker`, `rollerball`,
`gel`. See **Pens (`--pen`)**.

---

## Palette Presets (Built-in)

| Name | Pens | Width | Drawing order |
|------|------|-------|---------------|
| `stabilo_88` | 12 Stabilo Point 88 colours | 0.4 mm | light → dark, black last, as listed by `penpath info palettes` |

---

## Paper Presets (Built-in)

| Name | Size (mm) | Margins (mm) |
|------|-----------|--------------|
| `a4` | 210 × 297 | 10 all sides |
| `a3` | 297 × 420 | 10 all sides |
| `a5` | 148 × 210 | 10 all sides |
| `letter` | 215.9 × 279.4 | 10 all sides |
| `legal` | 215.9 × 355.6 | 10 all sides |
| `tabloid` | 279.4 × 431.8 | 10 all sides |
| `square_200` | 200 × 200 | 10 all sides |
| `square_300` | 300 × 300 | 10 all sides |

**Inline Format**: `WIDTHxHEIGHT[,MARGINS]` — one margin, e.g. `210x297,10`, or
four in top,right,bottom,left order, e.g. `300x200,15,10,15,10`.

**Project files** accept a scalar `paper.margin_mm` or `[top, right, bottom,
left]`, both round-tripping through `save_yaml`. The drawable area insets each
side and starts at `(left, top)`. `--margin` overrides for one run, `--fit
fit|fill|none` places the image (default `fit`), and `--dpi` sizes only `--fit
none`. A margin leaving no drawable area is a usage error.

---

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | Runtime error (file not found, vpype failed, image load failed) |
| 2 | Usage error (invalid args, missing required, bad filter param) |
| 3 | Validation error (project file invalid, config invalid, PFM settings invalid, profile file invalid, drawing cannot be fitted, or `--no-fit` drawing outside the bed) |

---

## Environment Variables

| Variable | Description |
|----------|-------------|
| `NO_COLOR` | Disable colors (standard, respected by `rich`) |
| `VISUAL` | Preferred editor for `config edit`; may include arguments (`code --wait`), falls back to `EDITOR`, then `notepad` on Windows or `vi` elsewhere. On Windows `.cmd` launchers on `PATH` (VS Code's `code.cmd`) are found too |
| `EDITOR` | Editor for `config edit` when `VISUAL` is unset; may include arguments |
| `XDG_CONFIG_HOME` | Base directory for config and profiles on every OS (`penpath` is appended) |
| `XDG_CACHE_HOME` | Base directory for the cache on every OS when `PENPATH_CACHE_DIR` is unset (`penpath` is appended) |
| `PENPATH_CACHE_DIR` | Cache for the depth and background-removal models and `depth=auto` maps (overrides `XDG_CACHE_HOME` and the platform cache folder) |

Default folders when those variables are unset:

| Platform | Config and profiles | Cache (models, depth maps) |
|----------|---------------------|----------------------------|
| Linux | `~/.config/penpath` | `~/.cache/penpath` |
| macOS | `~/Library/Application Support/penpath` | `~/Library/Caches/penpath` |
| Windows | `%LOCALAPPDATA%\penpath` | `%LOCALAPPDATA%\penpath\Cache` |

---

