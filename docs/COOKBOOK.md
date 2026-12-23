# penpath command cookbook

Every option, one example each, grouped by task. The commands run as written
from a folder holding `photo.jpg` (a test checks every one of them). For the
full reference of each command and flag see [CLI.md](CLI.md); for the basics
start with the [README](../README.md).

```bash
# Simple conversion with defaults
penpath convert input.jpg

# Not sure how to draw it? Five suggested commands (--render draws them on a sheet)
penpath suggest photo.jpg

# Custom output path (positional argument or -o/--output; give only one)
penpath convert input.jpg output.svg
penpath convert input.jpg -o output.svg

# Apply image filters before drawing
penpath convert photo.jpg -f grayscale -f "posterize:levels=4,dither=floyd_steinberg"

# Tonal range is normalized automatically; images already spanning at least
# 7/8 of 0-255 are left alone. Keep the original tones with:
penpath convert photo.jpg --no-auto-equalize

# Stretch a flat photo even when it has a few extreme pixels; or equalise it
penpath convert photo.jpg --auto-levels-clip 0.5
penpath convert photo.jpg -f clahe:clip_limit=0.02

# Black never becomes solid ink: cap real coverage (default 80%, 1 turns it off)
penpath convert photo.jpg --max-coverage 0.7

# Measure the drawn ink against the image's tone and redraw with the difference fixed
penpath convert photo.jpg --pfm flow_hatch --tone-feedback 1

# Make a depth map with the optional ml extra (99 MB model, downloaded once);
# --tiles finds more detail in small faces. The depth examples below read it,
# or give them depth=auto to let convert make and cache one.
penpath depth face.jpg -o face_depth.png --tiles

# Pen and ink with a depth map: the hatching bows over the subject's forms
penpath convert face.jpg --pfm pen_and_ink -s depth=face_depth.png -o depth-look.svg

# Lighten the background with a depth map (near = white) for any style
penpath convert face.jpg -o face.svg --pfm flow_hatch -f "depth_fade:depth=face_depth.png,strength=0.6"
penpath convert face.jpg -o face.svg --pfm flow_hatch -f depth_fade:depth=auto

# Shade the subject by its 3D form (light from the top left) for any style
penpath convert face.jpg -o face.svg --pfm flow_hatch -f shade:depth=face_depth.png
penpath convert face.jpg -o face.svg --pfm hatch -f "shade:depth=face_depth.png,strength=0.5,azimuth=45"

# Small or blurry photo (ml extra): enlarge it 4x first, only if it is small
penpath convert thumbnail.jpg -o drawing.svg --pfm flow_hatch --upscale
penpath upscale thumbnail.jpg

# Remove the background (ml extra): people by default, any main subject with
# --subject any; the transparent part is never drawn
penpath cutout family.jpg
penpath cutout dog.jpg --subject any
penpath convert family_cutout.png -o family.svg
penpath convert family.jpg -o family.svg --remove-background
penpath convert family_cutout.png -o family-ink.svg --pfm pen_and_ink -s skin=auto

# Keep the background, but blurred and lighter (ml extra for people/any;
# mask=family_cutout.png or depth=auto work too)
penpath convert family.jpg -o family.svg --pfm flow_hatch -f soft_background:mask=people
penpath convert dog.jpg -o dog.svg -f "soft_background:mask=any,strength=0.7,blur=6"
# Or keep the tones and draw the background with about half the lines
penpath convert family.jpg -o family.svg --pfm flow_hatch --background-density 0.5 --background-subject people
# ... or in another style, with 2 mm of paper round the subject
penpath convert family.jpg -o family.svg --pfm flow_hatch --background-pfm stipple --background-gap 2 --background-subject people
# ... or with a grey pen in its own layer, and the subject outlined
penpath convert family.jpg -o family.svg --pfm flow_hatch --background-pen "0.3,#8a8a8a" --subject-outline --background-subject people

# Sharpen before a line style for finer outlines (whiskers, hair):
penpath convert photo.jpg -o lines.svg --pfm contour:portrait -f "kernel:name=unsharp,sigma=2,mix=1.5"
# Outlines plus lines of equal depth (the subject's form), or the depth contours alone
penpath convert face.jpg -o topo.svg --pfm contour -s depth=face_depth.png
penpath convert face.jpg -o topo.svg --pfm contour -s depth=face_depth.png -s lines=false -s shape_levels=
# Tone before drawing: an S-curve, open shadows, levels, a red B&W filter
penpath convert photo.jpg -o curve.svg --pfm pen_and_ink -f curve:strength=0.5
penpath convert photo.jpg -o shadows.svg -f "shadows_highlights:shadows=0.6,radius=30"
penpath convert photo.jpg -o levels.svg --no-auto-equalize -f "levels:black=30,white=220,gamma=1.3"
penpath convert photo.jpg -o red.svg -f channel_mix:filter=red -f curve:strength=0.3
# Colour to grey chosen from the photo (keeps colours apart), half strength
penpath convert photo.jpg -o auto.svg -f channel_mix:filter=auto,strength=0.5
# Grainy photo (dim light, high ISO): remove the noise before a line style
penpath convert photo.jpg -o clean.svg --pfm pen_and_ink -f denoise
# Calm walls and sky before hatching (edge-preserving smoothing)
penpath convert photo.jpg -o calm.svg --pfm hatch -f guided:radius=8,eps=0.02
# A kernel of your own: rows separated by ';', values by spaces
penpath convert photo.jpg -o edges.svg --pfm contour -f "kernel:matrix=0 -1 0;-1 5 -1;0 -1 0"

# Spread a dark or flat photo evenly over the algorithm's own tone steps
penpath convert photo.jpg --pfm hatch --equalize-levels

# Palette mode masks pale paper as no ink by default; tune or override it:
penpath convert photo.jpg --palette stabilo_88 --background-threshold 6
penpath convert photo.jpg --palette stabilo_88 --no-background
penpath convert photo.jpg --pen fine --background

# The default local paper field follows lighting gradients and shadows; the
# global method uses one detected colour (with a lower cut-off it leaves a pale
# gradient as ink, which is the regression the local field fixes):
penpath convert photo.jpg --palette stabilo_88 --background-method local
penpath convert photo.jpg --palette stabilo_88 --background-method global --background-threshold 5

# Flat-colour artwork: one pen per pixel instead of mixing inks (the default):
penpath convert photo.jpg -o flat.svg --palette stabilo_88 --palette-split nearest
# Muted colour photos can be boosted before the palette split (1.0 is off):
penpath convert photo.jpg --palette stabilo_88 --palette-adapt
penpath convert photo.jpg --palette stabilo_88 --saturation 2.0

# Saved looks: sketch (the default) or clean outlines
penpath convert photo.jpg --style sketch -o sketch.svg
penpath convert photo.jpg --style outline -o outline.svg

# Adjust PFM (Sketch Lines) settings; -s wins over a look's value
penpath convert photo.jpg -s line_density=0.5 -s max_fill=90 -s seed=42

# Near-white source pixels stay blank paper; 1.0 opts out of the white pen lift
penpath convert photo.jpg -s white_threshold=0.9 -o white-lift.svg
penpath convert photo.jpg --pfm sketch_squares -s white_threshold=0.9 -o squares-white.svg

# Keep at least 15% of the darkest source tones uninked (1.0 opts out)
penpath convert photo.jpg -s max_tone_ink=0.85 -o hatched-dark.svg

# Grid hatching bends short strokes into a structured, graphic page; presets set the look
penpath convert photo.jpg --pfm sketch_squares -s seed=42
penpath convert photo.jpg --pfm sketch_squares:crosshatch-grid -s seed=42
# clean: no strokes across light areas, so eyes and mouths are drawn as islands
penpath convert photo.jpg --pfm sketch_squares:clean -s seed=42

# Keep each stroke in the dark area it starts in: no lines across lighter skin
# or mid grey to reach eyes and mouths (sketch_lines and sketch_squares; 1.0 = off)
penpath convert photo.jpg --pfm sketch_squares -s bridge_contrast=0.3 -o no-bridges.svg

# Spiral Sawtooth draws one continuous line; rings are round by default (shape=circle)
penpath convert photo.jpg --pfm spiral_sawtooth -s ring_spacing=4 -o spiral.svg
# cover grows the round rings into all four corners; ellipse keeps the old stretched look
penpath convert photo.jpg --pfm spiral_sawtooth -s shape=cover -o spiral-cover.svg
penpath convert photo.jpg --pfm spiral_sawtooth -s shape=ellipse -o spiral-ellipse.svg

# Hatch lays down straight, millimetre-spaced lines
penpath convert photo.jpg --pfm hatch -o hatch.svg
# Fit the tone bands to a flat photo's own range
penpath convert photo.jpg --pfm hatch -s auto_thresholds=true -o fitted.svg

# Patch Hatch: hand-drawn cross-hatching in small patches that follow the edges
penpath convert photo.jpg --pfm patch_hatch -s seed=42 -o patch_hatch.svg

# TSP art: one continuous line through darkness-weighted dots (one pen lift)
penpath convert photo.jpg --pfm tsp -s seed=42 -o tsp.svg

# Triangles: a mesh over darkness-weighted dots, small triangles where it's dark
penpath convert photo.jpg --pfm triangles -s seed=42 -s point_spacing=1.5 -o triangles.svg

# Edge sketch: short, nearly straight strokes grown along the edges (after img2plot)
penpath convert photo.jpg --pfm edge_sketch -s seed=42 -s min_length=4 -o edge_sketch.svg
# Relief: the subject's 3D shape, parallel lines raised by a depth map (near = up)
penpath convert face.jpg --pfm relief -s depth=face_depth.png -o relief.svg
# Make the depth map during convert (ml extra), more of the small forms, closer lines
penpath convert face.jpg -o relief.svg --pfm relief -s depth=auto -s detail=2 -s spacing=1.5
# The photo's eyes and mouth drawn on the raised surface too
penpath convert face.jpg --pfm relief -s depth=face_depth.png -s lines=true -o relief_lines.svg

# Regions: each part of the picture hatched in its own direction (buildings, clear parts)
penpath convert photo.jpg --pfm regions -s seed=42 -o regions.svg
# Bigger elements sharing one direction, and no scribbles
penpath convert photo.jpg --pfm regions -s merge=20 -s scribble=false -o regions.svg
# Near and far surfaces of the same colour as different elements (depth map)
penpath convert face.jpg --pfm regions -s depth=face_depth.png -s seed=42 -o regions.svg

# Squiggle: one wavy line per row, taller and tighter waves in dark areas
penpath convert photo.jpg --pfm squiggle -o squiggle.svg
# Wavefront: lines that sweep from an edge, crowd together in the dark and bend round shapes
penpath convert photo.jpg --pfm wavefront -o wavefront.svg
# Pen and ink: engraving-style cross-hatching made from the photo itself
penpath convert photo.jpg --pfm pen_and_ink -s skin=auto -o ink.svg

# Opt into the full tonal range (solid black areas included)
penpath convert photo.jpg -s max_fill=100 -o full-range.svg

# Choose pen and paper
penpath convert photo.jpg --pen fine --paper a4

# Paper fit: contain (the default), cover and crop, or use the --dpi pixel size
penpath convert photo.jpg -o fit.svg --paper 190x190 --fit fit
penpath convert photo.jpg -o fill.svg --paper 190x190 --fit fill
penpath convert photo.jpg -o none.svg --paper 190x190 --fit none --dpi 300

# Override margins for one run: one value or top,right,bottom,left
penpath convert photo.jpg -o margin.svg --paper 190x190 --margin 5
penpath convert photo.jpg -o sides.svg --paper 190x190 --margin 20,5,20,5

# Finish it with a frame: corner styles, an oval, a hatched band, hand-drawn lines
penpath convert photo.jpg -o framed.svg --frame rounded:lines=2,gap=2
penpath convert photo.jpg -o oval.svg --frame oval --frame-pen "0.5,#B01020"
# A caption sitting in the frame's line
penpath convert photo.jpg -o titled.svg --frame plain:lines=2 --text "Hello" --text-size 8 --text-at center,bottom --text-inset 0 --text-knockout 2

# Skip vpype (faster, less optimized)
penpath convert photo.jpg --no-vpype

# Preview the simulated plot as an image
penpath preview photo_plot.svg -o preview.png --px-per-mm 10
# Also show pen-up travel as thin light lines (default stays ink-only)
penpath preview photo_plot.svg -o travel_preview.png --travel

# Evaluate whole-page and ink-only SSIM, machine cost and ink coverage
penpath evaluate photo.jpg photo_plot.svg
penpath evaluate photo.jpg photo_plot.svg --json | jq '{likeness, masked_likeness}'

# Turn the reviewed SVG into G-code for a machine profile (stdout stays empty)
penpath gcode photo_plot.svg --profile generic -o plot.gcode
penpath gcode photo_plot.svg --profile generic --dry-run > plot.gcode
# A multi-pen SVG becomes one G-code layer per used pen, in layer order, with
# one pen-change block before each layer that follows the first
penpath convert photo.jpg -o palette_plot.svg --palette stabilo_88 -s seed=42
penpath gcode palette_plot.svg --profile generic -o palette_plot.gcode
# The marlin_pen template drives a 3D printer with a pen holder: it parks the
# page against the usable corner, ramps each landing and pauses to set every
# pen. Copy it under your own name and set your bed and pen offset first
# (docs/MACHINES.md); aquila is the same idea with measured numbers.
penpath convert photo.jpg -o card.svg --paper 170x170 -s seed=42
penpath gcode card.svg --profile marlin_pen -o card.gcode
# A servo plotter uses up/down commands instead of Z moves
penpath gcode card.svg --profile servo -o servo.gcode
# A page slightly past the usable area is fitted by default, with a warning on
# stderr; add --no-fit to keep the strict error instead
penpath gcode card.svg --profile aquila
# Place the page at a named spot or an exact pen-space lower-left corner; with
# neither, the profile's bed.page.placement decides
penpath gcode card.svg --profile marlin_pen --place center -o centred.gcode
penpath gcode card.svg --profile marlin_pen --at 20,20 -o corner.gcode
# Plot a frame around the page first, then pause to check the paper position
penpath gcode card.svg --profile marlin_pen --place center --frame --frame-pause -o framed.gcode
penpath preview framed.gcode -o framed.png

# Check the G-code without a machine: the PNG shows the bed, the page and the
# same ink as the SVG preview
penpath preview plot.gcode -o gcode_preview.png
```

`preview` and `evaluate` take either `--px-per-mm` (pixels per millimetre) or
`--dpi` (real dots per inch, divided by 25.4); the two flags are mutually
exclusive. `preview` defaults to 4 px/mm (about 101 DPI) and `evaluate` to 96
DPI (96/25.4 px/mm). A render above 40 MP is refused before any image is
allocated with `Render too large: ... above the 40 MP limit`; pass `--force`
to override that guard only (invalid values are still rejected). The flag on
`penpath convert --dpi` is different: it sets the drawn image size with
`--fit none`.

### Working resolution

Large photos are downscaled before drawing, so they take tens of seconds rather
than hours: a 12 MP photo on 190x190 mm paper with a 0.4 mm pen converted in
11.49 s on our VPS, and the reference `photo.jpg` with the default A4/0.3 mm
settings took 56 s. The `docs/TESTING.md#nightly-workload` section times a
reference `photo.jpg` convert. Penpath uses one pixel per pen width on the
longest side of the paper (`paper_longest_side_mm / pen_width_mm`, clamped to
256–1024 px) and never enlarges the source. Pixel-valued Sketch Lines settings
(`min_length`, `max_length`, `sample_step`) are interpreted in working-image
pixels and are
not scaled. The chosen size is printed on stderr and recorded in the SVG
metadata; the image rectangle on the page is unchanged. Override it with
`--max-resolution` or keep all source pixels with `--no-downscale`:

```bash
penpath convert photo.jpg --paper 190x190 --pen 0.4
# Working resolution: 475x358 px (source 4080x3072 px, scale 0.116)

penpath convert photo.jpg --max-resolution 800
penpath convert photo.jpg --no-downscale
penpath info image photo.jpg  # shows the resolution penpath would plan
```

Because the resolution comes from the paper, a smaller page **recomposes** the
image rather than shrinking an existing drawing: the same 0.4 mm pen cannot fit
the larger stroke set on less paper. To reproduce a reviewed drawing at a
smaller size, pin the working resolution with `--max-resolution`; with the same
settings the strokes are identical and only the page scale changes:

```bash
penpath convert photo.jpg -o large.svg --paper 190x107,0 --pen "0.4,#000000,fineliner" -s seed=42
penpath convert photo.jpg -o small.svg --paper 130x73,0 --pen "0.4,#000000,fineliner" -s seed=42 --max-resolution 475
```

### Progress and quiet mode

`convert` keeps stdout empty and reports progress on stderr. On a terminal it
shows a live bar; redirected to a log it writes one flushed line per stage, so
the log fills in while the command runs:

```bash
penpath convert photo.jpg 2>convert.log
# [1/6] Loading image... done in 0.1 s
# [2/6] Downscaling image... done in 1.4 s
# ...
# [6/6] Exporting SVG... done in 0.1 s
# Done in 20.9 s
# ✓ SVG saved to: photo_plot.svg

penpath convert photo.jpg --quiet  # no stderr output; errors still shown
```
