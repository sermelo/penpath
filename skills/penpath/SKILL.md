---
name: penpath
description: Turn a photo or image into a pen-plotter drawing with the penpath command line - pick a drawing style, prepare the photo, make the SVG, check a preview, and write G-code for a plotter or a 3D printer with a pen holder. Use when someone wants to plot, draw or engrave a picture with a pen plotter, turn a photo into line art, hatching, stippling or a single line, split a picture across coloured pens, or get plot-ready SVG or G-code.
---

# penpath

penpath turns a photo into lines a pen plotter can draw: photo -> SVG ->
G-code. The SVG is the step to review. **You can't judge a drawing from its
settings or its scores: render a preview and look at it, every time.**

## Set up

```bash
penpath --version
```

If it is missing, install it into a virtual environment. Python 3.11 to 3.13
only: on 3.14, pip silently installs the old 0.3.0.

```sh
python3 -m pip install penpath          # drawing, previews, G-code
python3 -m pip install "penpath[ml]"    # also cutout, erase, upscale, depth
```

The `ml` commands download a model on first use (5 to 180 MB each) and run
locally; the photo is never uploaded. Tell the user before a large download:
with `--no-download`, `cutout` stops instead when its model isn't there yet.

## Workflow

### 1. Look at the photo

Open the image yourself, and check its size:

```bash
penpath info image photo.jpg
```

Decide: what is the subject (person, animal, building, landscape, object)? Is
the background busy? Is the photo small, blurry, grainy or flat? Landscape or
portrait? Ask the user only for what you can't see and can't default: paper
size, pen width and colours, and the machine if they want G-code or give a time
limit (a 3D printer can take four times as long as a pen plotter). Without
answers use A4 and the 0.3 mm black pen, and say so.

### 2. Prepare it, if it needs it

A busy background is the most common reason a drawing is hard to read.
Removing it helps more than any setting, and so does cropping: a subject that
fills the page gets more detail. Small, grainy or flat photos have
their own fixes. See [references/prepare.md](references/prepare.md).

### 3. Pick two or three styles

| Subject | Try first | Then |
|---------|-----------|------|
| Person, portrait | `pen_and_ink` with `-s skin=auto` | `flow_hatch`, `contour:portrait` |
| Animal | `flow_hatch` | `pen_and_ink`, `contour:portrait`, `patch_hatch` |
| Building, street | `regions` with `-s merge=20 -s scribble=false` | `sketch_lines`, `hatch` |
| Landscape, soft tones | `stipple` | `flow_hatch`, `squiggle` |
| Object, logo, simple shape | `contour` | `hatch`, `edge_sketch` |
| "One single line" | `tsp` | `spiral_sawtooth` |
| "Quick to plot" | `contour` | `edge_sketch`, `tsp` |

[references/styles.md](references/styles.md) has every style with the settings
worth changing. `penpath suggest photo.jpg` prints five commands picked by
measuring the photo; check its guess of what the photo shows against what you
see. When nothing stands out, draw them all on one sheet (under a
minute). Its tiles are coarse, so use it to shortlist, not to decide:

```bash
penpath compare photo.jpg -o all_styles.png
```

### 4. Draw, preview, look

Fix the seed so that a rerun gives the same drawing, and set the paper to
match the photo's orientation (`--paper a4` is portrait, `--paper 297x210` is
A4 landscape, `210x148` A5 landscape). An A4 page usually takes from 10 seconds
to a minute or so.

```bash
penpath convert photo.jpg -o drawing.svg --pfm flow_hatch --paper a4 -s seed=42
penpath preview drawing.svg -o drawing.png
```

Open `drawing.png` and compare it with the photo:

- Is the subject recognizable at arm's length? Do eyes and mouth read?
- Does the subject stand out from the background?
- Are there solid black patches, or large areas that should not be empty?
- Is there dirt: short stray marks on skin, sky or walls?

### 5. Fix what you saw

Change one thing at a time and preview again.

| You see | Try |
|---------|-----|
| Subject lost in the background | `penpath cutout`, or `-f soft_background:mask=any` |
| Scribbles on a face | `--skin auto` (any tone style), `-s skin=auto` for `pen_and_ink` |
| Face is empty, weak mouth or eyes | crop closer; `flow_hatch` with `--skin auto --skin-share 0.5 --skin-island 5` |
| Shadow under the nose looks like a moustache | lower `skin_share` (`pen_and_ink`), or `flow_hatch` as above |
| Pale lips | `-f channel_mix:filter=green` (darkens reds) |
| Hatching spent on a dark background | cut the subject out: a plain dark background needs it too |
| Part of the subject is missing | it is as light as what is round it: `-f channel_mix:filter=auto`, or `regions`; after a cut-out, check the cut-out |
| Too dark, heavy | `--max-coverage 0.6`, or a wider `spacing` |
| Too pale, flat photo | `--auto-levels-clip 0.5`, `-f curve:strength=0.5` |
| Dark areas are one block | `-f shadows_highlights:shadows=0.6` |
| Specks everywhere | `-f denoise` |
| Blurred, no detail | `--upscale`, a finer pen, or larger paper |
| Weak outlines in a line style | `-f "kernel:name=unsharp,sigma=2,mix=1.5"` |
| Too long to plot | fewer lifts on a printer; a sparser style, smaller paper or a wider pen |

Two or three rounds are normally enough. If a style still doesn't work, change
the style instead of tuning it further.

### 6. Measure the cost

```bash
penpath evaluate photo.jpg drawing.svg --json
```

Read `machine_cost.total`: `drawing_length_mm`, `num_lifts` and
`ink_coverage_pct`. Many lifts make a plot slow and wear a printer's Z axis.
**Don't rank styles by the likeness scores**: a good outline drawing scores
low because most of its page is blank.

`evaluate` gives no plot time. For that, write G-code to a scratch file with the
user's profile, or a built-in one for that kind of machine, and read the summary. The machine matters
a lot: one drawing with 6300 lifts took 14 minutes on `servo`, 24 on `generic`
and 100 on `marlin_pen`, because a 3D printer lifts slowly.

### 7. G-code to hand over, only when asked

It needs a machine profile. See [references/machine.md](references/machine.md)
first: wrong bed or pen heights can damage a pen or a bed. If the user's machine
has no profile yet, make one from their answers with `penpath machine new` and
test it, as described there.

```bash
penpath gcode drawing.svg --profile generic -o drawing.gcode
penpath preview drawing.gcode -o drawing_gcode.png
```

### 8. Report

Show the preview image and give: the style and why, the paper and pen, the line
length and pen lifts, the estimated plot time and for which machine, the
pens to load in order when there is more than one, where the SVG is, and the
exact command that made it. Offer one alternative, not a list.

## Colour

One pen, one SVG layer. See [references/colour.md](references/colour.md) to
split a photo across a pen set, or to add one accent colour.

## Rules

- **stdout is for data, stderr for messages.** Exit codes: 0 success, 1 runtime
  error, 2 wrong usage, 3 invalid project, settings or profile. The error says
  what to fix; read it before you retry.
- **Ask penpath, don't guess.** `penpath info pfm NAME` lists a style's
  settings and defaults, `penpath info filters` the filters, and
  `penpath COMMAND --help` the options.
- `-s KEY=VALUE` sets a style's setting, `-f name:key=value,key=value` adds a
  filter. Filters run in the order given. Quote values with spaces, `;` or `#`.
- `convert` writes `<photo>_plot.svg` beside the photo without `-o`, and
  replaces an existing output file. Use a new name for each version you may want
  to compare.
- Styles named `engraving`, `property_hatch` and `depth_blend_hatch` in old
  examples were removed; the error names the replacement.
- To hand over a result the user can change later, write a project file: see the
  end of [references/styles.md](references/styles.md).
- `penpath gui` opens a window for the user. Don't start it to do your own work.
