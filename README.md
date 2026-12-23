# penpath

**Turn a photo into a drawing your pen plotter can draw.** penpath turns an
image into clean, plot-ready lines, shows you the result before you plot, and
writes the G-code for your machine. Ask your AI agent to do it, use the desktop
app, or type the commands yourself. It is free software (GPL-3.0-or-later).

[![PyPI](https://img.shields.io/pypi/v/penpath.svg)](https://pypi.org/project/penpath/)
[![Python 3.11 to 3.13](https://img.shields.io/badge/python-3.11%20%E2%80%93%203.13-blue.svg)](https://www.python.org/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Build status](https://github.com/sermelo/penpath/workflows/CI/badge.svg)](https://github.com/sermelo/penpath/actions)

| `pen_and_ink` | `spiral_sawtooth` | `flow_hatch` | `contour` |
|:---:|:---:|:---:|:---:|
| ![An astronaut drawn as a pen-and-ink engraving](docs/images/gallery/cutout_pen_and_ink_astronaut.png) | ![A cat drawn as one continuous spiral](docs/images/gallery/spiral_sawtooth_cat.png) | ![An astronaut drawn with curved hatching](docs/images/gallery/flow_hatch_astronaut.png) | ![A cat drawn as outlines](docs/images/gallery/contour_cat.png) |
| `squiggle` | `patch_hatch` | `hatch` | **Several pens** |
| ![Santa drawn as rows of waves](docs/images/gallery/squiggle_santa.png) | ![An owl drawn with hand-drawn patches](docs/images/gallery/cutout_patch_hatch_owl.png) | ![A cathedral wall drawn with straight hatching](docs/images/gallery/hatch_cathedral.png) | ![A sunflower drawn with a set of coloured pens](docs/images/gallery/cutout_palette_sunflower.png) |

Every picture above is a simulated plot, made by penpath from a free photo
with the style's default settings; the astronaut, owl and sunflower had their
background removed first ([see why](#remove-the-background-first)). The [gallery](docs/GALLERY.md) has every style with
its source photo and the command that made it.

## Why penpath

- **Works through your AI agent**: say "turn this photo into a drawing for my
  plotter". The penpath skill teaches the agent to pick a style, prepare the
  photo, look at the result and fix what is wrong.
- **A desktop app**: try styles and settings side by side, go back to any
  step, and export when you like one, without the command line.
- **Fifteen drawing styles**: engraving, flowing and straight hatching, hatching
  that changes direction with each part of the picture, sketchy lines, quick
  edge sketches, outlines, stippling, spirals, squiggles, triangle meshes, a 3D
  relief from a depth map, a single continuous line and more. Each style's defaults are its best look; change anything with `-s`.
- **Good results on real photos**: remove a busy background on your own
  computer, keep faces light and draw eyes and mouths as whole lines, with no
  online service and no image model.
- **Colour**: split a photo across your real pens (for example a Stabilo set),
  one SVG layer per pen.
- **See it before you plot it**: preview the plot, compare every style on one
  sheet, and score how close the drawing is to the photo.
- **Straight to the machine**: G-code for a pen plotter or a 3D printer with a
  pen holder, with pen-change pauses and a frame to check the paper.
- **Reproducible and scriptable**: the same seed always gives the same file
  (in the app a step keeps its seed, so it draws the same every time); use it
  from the command line, a YAML project file or Python.

## Quickstart

penpath runs on Linux, Windows and macOS. It needs Python 3.11, 3.12 or 3.13
(3.14 once vpype supports it); [Installation](#installation) has the details
for each OS. There are three ways to use it.

### With an AI agent

You need an agent that can run commands on your computer and look at images,
such as Claude Code or opencode. Install penpath, with the extra that removes
backgrounds:

```bash
pip install "penpath[ml]"
```

Then give the agent the [penpath skill](skills/penpath/SKILL.md). The easy way,
on any system, is to ask for it:

```text
Install the skill in https://github.com/sermelo/penpath/tree/main/skills/penpath
```

Start a new session and ask for a drawing:

```text
Turn owl.jpg into a drawing for my pen plotter: A4, one black 0.3 mm pen.
```

| The photo | A drawing penpath can make from it |
|:---------:|:----------------------------------:|
| ![A photo of an owl on a branch](docs/images/sources/owl.jpg) | ![The owl without its background, drawn as a pen-and-ink engraving](docs/images/gallery/cutout_pen_and_ink_owl.png) |

The skill teaches the agent which style suits which photo, how to prepare the
photo, to look at the preview before it answers, and what to ask before writing
G-code. penpath itself runs on your computer and uploads nothing, but the agent
may send the photo to its AI provider to look at it.

To install the skill by hand, copy its folder to where your agent looks for
skills. It follows the open [Agent Skills](https://agentskills.io) format. For
Claude Code on Linux or macOS:

```bash
git clone https://github.com/sermelo/penpath.git
mkdir -p ~/.claude/skills && cp -r penpath/skills/penpath ~/.claude/skills/
```

On Windows, in PowerShell:

```powershell
git clone https://github.com/sermelo/penpath.git
New-Item -ItemType Directory -Force "$HOME\.claude\skills"
Copy-Item -Recurse -Force penpath\skills\penpath "$HOME\.claude\skills"
```

### In the desktop app

Without Python: download the app for Windows, macOS or Linux from the
[Releases page](https://github.com/sermelo/penpath/releases) (from version
0.5.0; [how to open it](docs/GUI.md#download-the-app)). Or with pip:

```bash
pip install "penpath[gui]"
penpath gui photo.jpg
```

Pick a style from *View > Style gallery* (Ctrl+G), change its settings in the
Inspector, draw a few versions side by side and compare them, then
*File > Export* (Ctrl+E) the SVG and the G-code for your machine. Every change
is a step in a tree, so you can always go back and branch.

![The penpath window with a flow_hatch owl and three spacings to choose from](docs/images/gui/main_window.png)

The [GUI guide](docs/GUI.md) walks through a first drawing step by step. On a
minimal Linux install Qt may need `sudo apt install libegl1 libxkbcommon0`.

### On the command line

```bash
pip install penpath
```

Turn a photo into a drawing, look at it, and make the G-code:

```bash
# Photo -> plot-ready SVG (cathedral_plot.svg), in the default style
penpath convert cathedral.jpg --paper 297x210

# See what the plot will look like
penpath preview cathedral_plot.svg -o cathedral_preview.png

# SVG -> G-code for your machine
penpath gcode cathedral_plot.svg --profile generic -o cathedral.gcode
```

| The photo | The preview of the plot |
|:---------:|:-----------------------:|
| ![A cathedral facade photo](docs/images/sources/cathedral.jpg) | ![The cathedral drawn with sketchy strokes](docs/images/gallery/sketch_lines_cathedral.png) |

The sections below show each option as a command-line flag. An agent with the
skill uses these same flags; in the desktop app they are settings in the
Inspector's Image, Style, Pens, Page and Text tabs.

## Pick a style for your photo

Choose a style with `--pfm`. Different photos suit different styles:

| Style | Works best on | Example |
|-------|---------------|:-------:|
| `pen_and_ink` | People and animals with a clear subject. Engraving-style cross-hatching that keeps light areas as paper and draws eyes and mouths as whole lines. | ![owl](docs/images/gallery/pen_and_ink_owl.png) |
| `flow_hatch` | Faces, fur and folds: curved lines that follow the shapes in the photo. | ![astronaut](docs/images/gallery/flow_hatch_astronaut.png) |
| `sketch_lines` (default) | Buildings and strong light: free sketchy strokes, lit areas stay paper. | ![cathedral](docs/images/gallery/sketch_lines_cathedral.png) |
| `hatch` | Architecture and graphic images: straight lines in up to four directions. | ![cathedral](docs/images/gallery/hatch_cathedral.png) |
| `sketch_squares` | Portraits with a textured, graphic look: short strokes on a grid. | ![Santa](docs/images/gallery/sketch_squares_santa.png) |
| `patch_hatch` | Feathers, foliage and texture: small hand-drawn patches of lines. | ![owl](docs/images/gallery/patch_hatch_owl.png) |
| `contour` | Animals, faces and simple shapes: clean outlines only (feature lines, shape edges, silhouette), very little ink. | ![cat](docs/images/gallery/contour_cat.png) |
| `edge_sketch` | Animals, buildings and objects with clear edges: a quick notebook sketch of short, nearly straight strokes along the edges, light areas left open. Little ink. | ![cat](docs/images/gallery/edge_sketch_cat.png) |
| `spiral_sawtooth` | A face or animal filling the frame: one continuous spiral, no pen lifts. | ![cat](docs/images/gallery/spiral_sawtooth_cat.png) |
| `squiggle` | Portraits with clear light and dark: one wavy line per row, fast to plot. | ![Santa](docs/images/gallery/squiggle_santa.png) |
| `wavefront` | Portraits and simple shapes with strong light and dark: lines that sweep across the page, crowd together in the dark and bend round the subject. Few pen lifts. | ![Santa](docs/images/gallery/wavefront_santa.png) |
| `tsp` | High-contrast subjects: the whole picture as one single line. | ![astronaut](docs/images/gallery/tsp_astronaut.png) |
| `triangles` | A light subject on a dark background, or a cut-out: a mesh of triangles, small where it's dark, large where it's light. | ![astronaut](docs/images/gallery/triangles_astronaut.png) |
| `relief` | Animals and objects with a clear 3D shape: parallel lines raised where the subject is near, like a terrain plot, with few pen lifts. Needs a depth map (`-s depth=auto`, `ml` extra). | ![owl](docs/images/gallery/relief_owl.png) |
| `regions` | Buildings and pictures made of clear parts: each part hatched in its own direction (walls along their courses, windows across them), small dark parts solid, texture such as feathers scribbled. | ![cathedral](docs/images/gallery/regions_cathedral.png) |
| `stipple` | Landscapes and soft tones: dots that gather in the dark areas. | ![lake](docs/images/gallery/stipple_lake.png) |

```bash
penpath convert photo.jpg -o ink.svg --pfm pen_and_ink
penpath convert photo.jpg -o spiral.svg --pfm spiral_sawtooth
penpath convert photo.jpg -o grid.svg --pfm sketch_squares:crosshatch-grid
```

`regions` can also pick each part's style from its texture automatically:
`-s auto_style=true` gives fur and feathers `flow_hatch`, fine grain and
smooth areas `stipple`, and keeps straight courses and small details in their
own drawing; explicit `treatments` still win. `-s debug_csv=parts.csv` writes
the per-part features and chosen class for tuning, and `-s debug_map=map.png`
writes a colour map.

| `regions` | `regions -s auto_style=true` |
|:---:|:---:|
| ![Owl in plain regions](docs/images/gallery/regions_owl.png) | ![Owl with automatic texture styles](docs/images/gallery/regions_owl_auto_style.png) |
| ![Cathedral in plain regions](docs/images/gallery/regions_cathedral.png) | ![Cathedral with automatic texture styles](docs/images/gallery/regions_cathedral_auto_style.png) |

Not sure which one suits your photo? Ask for five suggestions: ready-to-run
commands, best first, with the reason for each. Add `--render` to see them drawn
on one sheet. The desktop app has them too, under *View > Suggest styles*. Or draw
every style on one sheet:

```bash
penpath suggest photo.jpg
penpath compare photo.jpg -o all_styles.png
```

`penpath info pfms` lists every style and its presets, and
`penpath info pfm flow_hatch` shows one style's settings. The
[gallery](docs/GALLERY.md) has every source photo and command.

## Lights and catchlights

Fairy lights, bokeh and stars can be drawn as clean, deliberate marks instead
of being hatched over or left as ragged white holes:

```bash
penpath convert photo.jpg -o lights.svg --pfm flow_hatch --points mark=star,size=1.5,max=80
```

Each small bright point gets a clean paper disc capped to its measured size,
with a `star`, a tiny `ring`, or `none` (just the clean hole). A point must be
locally brighter than the ring around it on at least 7 of 8 sides, and `max`
keeps the strongest contrast x size first. Catchlights in skin stay clean
paper with no star by default; larger skin highlights are ignored. With
`--palette` the mark uses the pen closest to the light's colour. Without
`--points` the drawing is unchanged.

| Without `--points` | With `--points mark=star,size=4,max=40` |
|:---:|:---:|
| ![Bokeh lights as plain contour circles](docs/images/gallery/lights_bokeh_before.png) | ![The same bokeh crop with clean star marks inside the lights](docs/images/gallery/lights_bokeh_after.png) |

(CC0 bokeh photo by Clem Onojeghuo, [Wikimedia](https://commons.wikimedia.org/wiki/File:Bokeh_the_lights_of_Christmas_(Unsplash).jpg) /
[Unsplash](https://unsplash.com/photos/FQ5N5gb9Cao), cropped to a cluster of
lights and drawn with `contour` on a 150x100 mm page so the marks stand out.)

## Keep faces light in any style

`--skin auto` keeps faces light and readable in every tone style (`flow_hatch`,
`hatch`, `patch_hatch`, `regions`, ...), not only `pen_and_ink`:

```bash
penpath convert face.jpg -o face.svg --pfm flow_hatch --skin auto
```

Only the darkest `--skin-share` (default `0.15`) of each skin patch gets ink;
the rest is lifted towards paper, and eyes and mouths are drawn as fine feature
lines on top (including in `regions`, where skin parts also become a calm
`skin` kind). The lift fades over a short tone ramp at the mask edge so the
face does not look pasted on. Smaller skin-sized patches than `--skin-island`
are ignored. Use `--skin path/to/mask.png` to supply your own mask
(white = skin), or `--skin off` (the default) to leave the photo untouched.

| Without `--skin` (Vermeer portrait crop) | With `--skin auto` |
|:---:|:---:|
| ![flow_hatch portrait before skin handling](docs/images/gallery/skin_girl_flow_hatch_before.png) | ![flow_hatch portrait with light skin and feature lines](docs/images/gallery/skin_girl_flow_hatch_after.png) |

## Add text to a drawing

Put a caption on the page in a single-stroke font, ready to plot:

```bash
penpath convert photo.jpg -o card.svg --text "Feliz Navidad" --text-font scripts --text-size 12 --text-at right,top
penpath text "2026" -o name.svg --at center,middle --size 18
```

`--text` is repeatable: repeated lines stack as one block in the anchor's
direction, and are placed on the main pen's layer by default (no extra pen change in
G-code), or the pen given with `--text-pen`. `--text-knockout MM` clears
nearby drawing strokes so a caption sits on clean paper over full-bleed art.
`--text-at` anchors it (`left|center|right,top|middle|bottom`) to the page
margin, or with `--text-relative-to drawing` to the drawing's ink;
`--text-position X,Y` places it at an exact point in millimetres. The final
bounding box of each line is reported in millimetres. Use a project file
`text:` list for lines with different fonts or sizes. `penpath text` makes a
text-only SVG.

## Put a frame round it

Finish a drawing like a card or a framed print:

```bash
penpath convert photo.jpg -o framed.svg --frame rounded:lines=2
```

There are nine styles (`plain`, `rounded`, `cut`, `notched`, `oval`, `arch`,
`band`, `corners`, `sketch`), with as many lines as you like and their own pen
if you want (`--frame-pen`). See them in the [gallery](docs/GALLERY.md#frames).

![The owl in ten different frames](docs/images/gallery/frames_owl.png)

## Small photos: upscale first

A thumbnail or a photo saved from a chat draws blurred, with stray marks from
its JPEG blocks. `--upscale` makes it 4x larger first with a 5 MB local model
(Real-ESRGAN, BSD-3-Clause, about 2 s; optional `ml` extra), only when the
photo is smaller than penpath's working resolution:

```bash
penpath convert thumbnail.jpg -o drawing.svg --pfm flow_hatch --upscale
```

| Drawn as it is (250x300 px JPEG) | `--upscale` |
|:--------------------------------:|:-----------:|
| ![Small cat photo in flow_hatch, blurred eyes](docs/images/gallery/small_cat_flow_hatch_plain.png) | ![Small cat photo upscaled first, in flow_hatch](docs/images/gallery/small_cat_flow_hatch_up.png) |

## Remove the background first

The single biggest improvement for most photos. A busy background costs ink,
plotting time and attention; without it the subject stands out on clean paper
and gets a crisp outline. `penpath cutout` removes it on your own computer
with a small open model (Apache-2.0, downloaded once; needs the optional `ml`
extra), and `convert` draws the transparent part as blank paper:

```bash
penpath cutout family.jpg                         # people (default)
penpath cutout dog.jpg --subject any              # animals, objects, plants
penpath convert family_cutout.png -o family.svg --pfm pen_and_ink -s skin=auto
```

Or in one step: `penpath convert family.jpg -o family.svg --remove-background`
(`--remove-background=any` for other subjects). The `people` model keeps
only people, so use `any` when a person holds something that belongs in the
picture (the astronaut's helmet below). For people, `-s skin=auto`
finds faces and hands by colour and keeps them light, so only the shadow side
of a face is hatched. The same style, with and without the cut-out:

| Photo | Drawn as it is | Background removed first |
|:-----:|:--------------:|:------------------------:|
| ![Astronaut photo](tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn with the background](docs/images/gallery/pen_and_ink_astronaut.png) | ![Astronaut drawn after penpath cutout](docs/images/gallery/cutout_pen_and_ink_astronaut.png) |
| ![Santa photo](tests/fixtures/images/reference/santa.jpg) | ![Santa drawn with the background](docs/images/gallery/portrait_direct.png) | ![Santa drawn after penpath cutout](docs/images/gallery/portrait_cutout.png) |
| ![Owl photo](docs/images/sources/owl.jpg) | ![Owl drawn with the branches](docs/images/gallery/pen_and_ink_owl.png) | ![Owl drawn after penpath cutout](docs/images/gallery/cutout_pen_and_ink_owl.png) |
| ![Sunflower photo](docs/images/sources/sunflower.jpg) | ![Sunflower in colour with the leaves](docs/images/gallery/palette_sunflower.png) | ![Sunflower in colour after penpath cutout](docs/images/gallery/cutout_palette_sunflower.png) |

To keep the scene but let it recede, blur and lighten the background instead
of removing it (same model, same `ml` extra):

```bash
penpath convert owl.jpg -o owl.svg --pfm patch_hatch -f soft_background:mask=any
penpath convert family.jpg -o family.svg --pfm flow_hatch -f "soft_background:mask=people,strength=0.7,blur=6"
```

| Drawn as it is | Soft background | Background removed |
|:--------------:|:---------------:|:------------------:|
| ![Owl in patch_hatch with the branches](docs/images/gallery/patch_hatch_owl.png) | ![Owl in patch_hatch with a soft background](docs/images/gallery/soft_background_owl.png) | ![Owl in patch_hatch after penpath cutout](docs/images/gallery/cutout_patch_hatch_owl.png) |

Strength sets how much lighter the background is, and so how few lines it gets
(owl in `patch_hatch`, 119 m of line without the filter):

| Low (`strength=0.3`) | Medium (`strength=0.5`, default) | High (`strength=0.7`) |
|:--------------------:|:--------------------------------:|:---------------------:|
| ![Owl with a slightly lighter background](docs/images/gallery/soft_background_owl_s03.png) | ![Owl with a lighter background](docs/images/gallery/soft_background_owl.png) | ![Owl with a faint background](docs/images/gallery/soft_background_owl_s07.png) |
| 86 m of line | 78 m | 54 m |

`strength` (default 0.5) sets how much lighter, `blur` (default 3 px) how much
calmer, and `contrast` (default 1) below 1 flattens it into one even tone.
At high strength add `floor` so the background gets sparser but never blank:

| `flow_hatch` as it is | `strength=0.8,contrast=0.5,floor=0.1` |
|:---------------------:|:-------------------------------------:|
| ![Owl in flow_hatch with the branches](docs/images/gallery/flow_hatch_owl.png) | ![Owl in flow_hatch with a sparse background](docs/images/gallery/soft_background_owl_floor.png) |

```bash
penpath convert owl.jpg -o owl.svg --pfm flow_hatch -f "soft_background:mask=any,strength=0.8,contrast=0.5,floor=0.1"
```

To leave detail out on purpose, the way a hand drawing finishes — a facade
whose lower floor is only sketched, quiet corners on a portrait — fade the
tone gradually with `vignette` (`mode=edges|bottom|subject`, `inner` where the
fade starts, `outer` where it is full):

```bash
penpath convert photo.jpg -o cathedral.svg --pfm hatch -f "vignette:mode=bottom,strength=0.85,inner=0.35,outer=0.9"
penpath convert face.jpg -o portrait.svg --pfm hatch -f "vignette:mode=edges,strength=0.8"
penpath convert family.jpg -o family.svg --pfm hatch -f "vignette:mode=subject,mask=people,strength=0.8"
```

| Cathedral as it is | Lower floor left unfinished (`mode=bottom`) |
|:------------------:|:---------------------------------------------:|
| ![Cathedral facade photo](docs/images/sources/cathedral.jpg) | ![Cathedral with the lower floor faded out](docs/images/gallery/vignette_cathedral_bottom.png) |

It suits styles that draw absolute tone (`hatch`, `patch_hatch`,
`flow_hatch`); more in the [gallery](docs/GALLERY.md#or-keep-it-soft).

It helps least when the subject already fills the frame (a close-up face) or
the background is the picture (a landscape, a building). Make sure you may
use the photo: the people in it have a say.

## Colour: one layer per pen

`--palette` splits a colour photo across a set of real pens. Each pen becomes
one SVG layer, drawn light to dark, and the G-code pauses for every pen change.
Colours are mixed like printed inks: a colour no pen has is drawn with up to
two colour pens plus black, so their hatching blends on the paper
(`--palette-split nearest` gives each pixel one pen instead):

```bash
penpath convert photo.jpg -o colour.svg --palette stabilo_88
penpath info palette-match photo.jpg --palette stabilo_88   # which pens it uses
```

Use the built-in Stabilo Point 88 set or list your own pens inline
(`--palette "red=0.4,#E4002B;blue=0.4,#1B4C9E"`). The
[gallery](docs/GALLERY.md#colour) shows the result.

Portraits are handled with care: skin detected by colour is kept mostly as
paper with only a light warm pen (Lab lightness >= 65, such as pink or light
orange) in the shadows, never brown, bright red or black; if the palette has no
such pen, skin stays paper. The black key layer uses the smooth XDoG
feature-line tracer on faces, and `soft_background` blurs and lightens in CIE
Lab before separation so a softened green tree stays green instead of drifting
to brown or fading to black outlines only.

Some foliage falls between two pens in hue, for example olive or khaki
Christmas-tree needles between a green and a brown pen. The `hue` filter
rotates a soft hue window before separation, so those colours reach the pen
you mean: `-f hue:from=auto,to=pen:green` finds the dominant colour far from
the palette pens and turns it toward the green pen, protecting skin and
leaving pale neutrals alone. Warm lights inside the hue window change too.

To keep one pen and its style but draw one coloured thing in another pen, use
`--colour-pen`: the part of the photo near that pen's colour (deep colours,
skin left out) moves to it as its own layer. Santa's red hat and suit in red,
the rest in black ([result](docs/images/gallery/colour_pen_santa.png)):

```bash
penpath convert photo.jpg -o accent.svg --pfm flow_hatch --colour-pen "0.4,#E4002B"
```

Add `--background-pen` for a third pen on the background. Options after `@`
tune the match (`hue`, `width`, `min_chroma`, `min_saturation`, `min_area`,
`protect=none`), or `mask=PATH` takes the region from a mask file instead.

## Check it before you plot

```bash
# Photo -> photo_plot.svg
penpath convert photo.jpg

# Simulated plot, with pen-up travel drawn as thin lines
penpath preview photo_plot.svg -o preview.png --travel

# How close is the drawing to the photo, and how long will it take?
penpath evaluate photo.jpg photo_plot.svg
```

`evaluate` reports likeness (SSIM over the page, over the inked area and over
edges), tone, and the machine cost: drawing length, pen-up travel, pen lifts
and ink coverage per pen. Add `--json` for scripts.

## Send it to your machine

A machine profile describes your plotter: bed size, how the pen goes up and
down (Z axis or servo), speeds and what happens at a pen change. Templates
ship for a Marlin 3D printer with a pen holder (`marlin_pen`), a servo plotter
(`servo`) and a plain Z-lift plotter (`generic`):

```bash
penpath machine new   # a few questions about your printer, plotter or V-plotter
penpath gcode photo_plot.svg --profile generic --place center --frame --frame-pause -o plot.gcode
```

`penpath machine new` saves your machine under the name you give it, to use with
`--profile` in place of `generic`; `penpath machine edit NAME` changes it later.
`--frame` draws the page outline first and `--frame-pause` waits so you can check the paper. [docs/MACHINES.md](docs/MACHINES.md)
walks through setting up a machine, and [docs/AQUILA.md](docs/AQUILA.md) is a
worked example on a Voxelab Aquila 3D printer.

A diode laser engraver can burn the same drawings: import the SVG into
LightBurn, LaserGRBL or xTool Creative Space as lines, or write GRBL laser
G-code where each pen becomes a beam power (darker pen, more power) in one job.
The `laser_grbl` template is untested on real hardware; read
[docs/LASER.md](docs/LASER.md) and its safety section first.

```bash
penpath gcode photo_plot.svg --profile laser_grbl -o laser.gcode
```

## Tune it

```bash
# Change a style's settings (list them with: penpath info pfm sketch_lines)
penpath convert photo.jpg -s line_density=0.5 -s seed=42

# Pen, paper, fit and margin
penpath convert photo.jpg --pen 0.4 --paper 190x190 --fit fill --margin 5

# Prepare the image: filters run in order before drawing
penpath convert photo.jpg -f clahe -f "gaussian_blur:radius=1"

# An outline pass on top of light hatching
penpath convert photo.jpg --style outline -o outline.svg
```

Keep a setup you like in a YAML project file and run it again on any photo:

```yaml
version: 1
image:
  path: "photo.jpg"
  filters: {}                  # or steps: [{name: clahe}, ...]
pfm:
  pfm_type: flow_hatch
  settings: {seed: 42}
pen: {name: fine, width_mm: 0.3}
paper: {name: a4, width_mm: 210, height_mm: 297}
output_path: "plot.svg"
```

```bash
penpath convert photo.jpg --project my_project.yaml
```

The [cookbook](docs/COOKBOOK.md) has an example of every option, and
[docs/CLI.md](docs/CLI.md) is the full reference (every flag, filter, paper,
pen and project-file key).

## From Python

```python
import penpath

drawing = penpath.convert("photo.jpg", pfm="pen_and_ink", paper="a4", output="plot.svg")
penpath.preview(drawing, "preview.png")
result = penpath.gcode("plot.svg", profile="generic", output="plot.gcode")
print(result.estimated_seconds)
```

To see what a drawing is made from without drawing it, `prepare_images` runs
the image stage of `convert` and `apply_filters` re-runs any filter pipeline on
its result (the same code `convert` uses, so the pixels are identical):

```python
from penpath.core import build_filter_pipeline, build_project

project = build_project("photo.jpg", filters=["clahe", "contrast:factor=1.3"])
prepared = penpath.prepare_images(project)
prepared.filtered[0].save("prepared.png")  # one greyscale image per pen

lighter = build_filter_pipeline(["clahe", "gamma:gamma=0.8"])
[image] = penpath.apply_filters(prepared.image, lighter, pens=prepared.pens)
```

A long conversion can be stopped from another thread (a GUI's Cancel button):
give it a reporter whose `cancelled()` returns True. penpath checks it between
stages and inside the long loops, raises `penpath.Cancelled` and writes no
output file:

```python
import threading

stop = threading.Event()

class Progress:
    def start(self, name): print(name)
    def finish(self): pass
    def message(self, text, *, markup=True, style=None): pass
    def set_total_stages(self, total): pass
    def cancelled(self): return stop.is_set()  # polled often: keep it cheap

try:
    penpath.convert("photo.jpg", output="plot.svg", reporter=Progress())
except penpath.Cancelled:
    print("stopped, plot.svg not written")
```

## Installation

penpath runs on Linux, Windows and macOS:

```bash
python3 -m pip install penpath            # the command line and the library
python3 -m pip install "penpath[ml]"      # also background removal and depth maps
python3 -m pip install "penpath[gui,ml]"  # also the desktop app
```

penpath supports Python 3.11 to 3.13. vpype 1.15 declares
`Requires-Python <3.14`, so penpath does too until a vpype release supports
3.14. On Python 3.14, pip finds no release of this version and installs
penpath 0.3.0, the last one that allowed 3.14; use Python 3.13 instead.

On **Windows**, install Python 3.13 from
[python.org](https://www.python.org/downloads/) (keep "Add python.exe to PATH"
ticked), then in PowerShell or Command Prompt use the Python launcher `py`:

```powershell
py -m pip install penpath
py -m pip install "penpath[ml]"
py -m pip install "penpath[gui,ml]"
```

If `penpath` itself is not on `PATH`, run `py -m penpath` (or activate the
environment where you installed it).

On **macOS**, install Python 3.11 to 3.13 (for example Python 3.13 from
python.org) and run the `python3 -m pip install` commands above. On an Intel
Mac pip picks onnxruntime 1.23.2 for `ml`, the last version with Intel wheels.

Processors:

| | Status |
|---|---|
| Linux, Windows and macOS on x86-64 or 64-bit ARM (Apple silicon, Raspberry Pi 4/5 with the 64-bit OS, Snapdragon laptops) | Tested by CI, with the `ml` and `gui` extras. Intel Macs are tested after each merge, not on pull requests. |
| 32-bit ARM (armv7: 32-bit Raspberry Pi OS, older Pis) | May work, not tested. Few packages have ready-made wheels, so pip may compile them, which is slow. No `ml`: onnxruntime has no 32-bit ARM version. |
| RISC-V, ppc64le, s390x, 32-bit x86 | Not supported. |

- vpype, which merges, simplifies and sorts the lines for a shorter plot, is
  installed with penpath since 0.4.0. The old `penpath[vpype]` still works.
- `ml` adds onnxruntime for `penpath cutout` (background removal),
  `penpath erase` (paint objects out of a photo),
  `penpath upscale` (small photos 4x larger) and `penpath depth` (depth maps).
  The small open models are downloaded on first use into penpath's cache folder
  (see below).
- `gui` adds PySide6 for `penpath gui`, the desktop app (see the
  [GUI guide](docs/GUI.md)), with the Inter and Hanken Grotesk fonts (SIL OFL).
- To try what isn't released yet, see
  [Install the latest version from the repository](#install-the-latest-version-from-the-repository).

Where penpath keeps its files:

| | Linux | macOS | Windows |
|---|---|---|---|
| Config (`config.toml`, `profiles.yaml`, `machines/`) | `~/.config/penpath` (`$XDG_CONFIG_HOME/penpath`) | `~/Library/Application Support/penpath` | `%LOCALAPPDATA%\penpath` |
| Cache (models, depth maps) | `~/.cache/penpath` (`$XDG_CACHE_HOME/penpath`) | `~/Library/Caches/penpath` | `%LOCALAPPDATA%\penpath\Cache` |

`XDG_CONFIG_HOME` and `XDG_CACHE_HOME` override the config and cache folders
on every OS when set; `PENPATH_CACHE_DIR` overrides the cache folder alone.
`penpath config path` prints the config file in use.

### Install the latest version from the repository

The `main` branch has the changes made since the last release on PyPI. It
passes the automatic tests, but it isn't released: commands and settings may
still change. You need [git](https://git-scm.com/downloads) and Python 3.11 to
3.13.

```bash
python3 -m pip uninstall -y penpath
python3 -m pip install "penpath[gui,ml] @ git+https://github.com/sermelo/penpath.git@main"
```

On Windows:

```powershell
py -m pip uninstall -y penpath
py -m pip install "penpath[gui,ml] @ git+https://github.com/sermelo/penpath.git@main"
```

Leave out `[gui,ml]` for the command line alone.

**Always uninstall first**, also to update. `main` often has the same version
number as the last release, and then pip keeps the code you have, even with
`--upgrade`, without an error. Your settings and downloaded models stay.

- **Update**: run the same two commands again.
- **See which commit you have**: `python3 -m pip freeze` shows it at the end of
  the `penpath @ git+https...` line. `penpath --version` only shows the version
  number.
- **Install one commit or release**: put it in place of `main`, for example
  `penpath.git@b04426a` or `penpath.git@v0.4.0`.
- **Go back to the released version**: uninstall, then
  `python3 -m pip install "penpath[gui,ml]"`.

From a clone, without the development tools (no need to uninstall first: pip
always reinstalls from a folder):

```bash
git clone https://github.com/sermelo/penpath.git
cd penpath
python3 -m pip install ".[gui,ml]"    # again after each git pull
```

### Set up for development

```bash
git clone https://github.com/sermelo/penpath.git
cd penpath
uv sync --extra dev
bash scripts/nightly.sh    # everything CI runs, the slow quality gates included
```

[docs/TESTING.md](docs/TESTING.md) explains the test suite and quality gates.

## How it works

```
photo ─▶ filters ─▶ drawing style (PFM) ─▶ line optimisation ─▶ SVG ─▶ G-code
         contrast,   hatching, stipple,     simplify, merge,      mm,     machine
         blur,       spiral, one line...    sort (+ vpype)        one     profile
         depth fade                                               layer
                                                                  per pen
```

1. The photo is oriented, scaled to a working size and its tones normalised;
   optional filters and background removal run first.
2. A drawing style (a *PFM*, pen follower module) turns the pixels into lines.
   With a palette, each pen gets its own share of the image and its own pass.
3. The lines are simplified, joined and ordered so the pen travels as little
   as possible.
4. The SVG uses millimetres, with one Inkscape layer per pen. `penpath gcode`
   places it on your machine's bed and writes the G-code.

## Documentation

| | |
|---|---|
| [AI skill](skills/penpath/SKILL.md) | Teaches an AI agent to use penpath ([install](#with-an-ai-agent)) |
| [Desktop app](docs/GUI.md) | `penpath gui`: steps, branches, variants, compare, export |
| [CLI reference](docs/CLI.md) | Every command, flag, filter, paper, pen and file format |
| [Gallery](docs/GALLERY.md) | Every style, the source photos and the commands |
| [Cookbook](docs/COOKBOOK.md) | One example per option, grouped by task |
| [Machines](docs/MACHINES.md) | Setting up a plotter or 3D printer with a pen holder |
| [Laser](docs/LASER.md) | Engraving penpath drawings with a diode laser, and laser safety |
| [Testing](docs/TESTING.md) | Test suite and quality gates |
| [Changelog](CHANGELOG.md) | What changed in each release |

Bugs and ideas: [GitHub Issues](https://github.com/sermelo/penpath/issues).

## License

penpath is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY; see [LICENSE](LICENSE).

The example photos are public domain or CC0; their sources are listed in
[docs/images/sources/README.md](docs/images/sources/README.md) and
[tests/fixtures/images/reference/README.md](tests/fixtures/images/reference/README.md).
