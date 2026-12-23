#!/usr/bin/env bash
# Regenerate every picture in the README and docs/GALLERY.md.
# Run from anywhere: bash examples/gallery/generate.sh
# The portrait example uses `penpath cutout`, which needs the `ml` extra
# (pip install "penpath[ml]") and downloads a 176 MB model on first use; the
# relief examples use the 99 MB depth model from the same extra, the small-photo
# examples the 5 MB upscaling model.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ -x .venv/bin/penpath ]; then PATH="$PWD/.venv/bin:$PATH"; export PATH; fi

SRC=docs/images/sources
REF=tests/fixtures/images/reference
OUT=docs/images/gallery
BUILD=build/gallery
mkdir -p "$BUILD" "$OUT" docs/images/pens docs/images/styles docs/images/spiral-sawtooth

# preview SVG_OR_GCODE PNG [px-per-mm]: render a simulated plot.
preview() { penpath preview "$1" -o "$2" --px-per-mm "${3:-2.86}" > /dev/null 2>&1; }

# draw NAME IMAGE [convert options...]: A4 (a later --paper wins), seed 42, a 0.3 mm
# pen, then a preview.
draw() {
  local name=$1 image=$2
  shift 2
  penpath convert "$image" -o "$BUILD/$name.svg" --paper a4 --max-resolution 800 -s seed=42 -q "$@"
  preview "$BUILD/$name.svg" "$OUT/$name.png"
}

# One example per drawing style, each on a photo that suits it.
draw sketch_lines_cathedral "$SRC/cathedral.jpg" --pfm sketch_lines --paper 297x210
draw sketch_squares_santa "$REF/santa.jpg" --pfm sketch_squares:crosshatch-grid
draw contour_cat "$SRC/cat.jpg" --pfm contour:portrait
draw kernel_contour_cat "$SRC/cat.jpg" --pfm contour:portrait -f "kernel:name=unsharp,sigma=2,mix=1.5"
draw stipple_lake "$REF/photo.jpg" --pfm stipple --paper 297x210
draw edge_sketch_cat "$SRC/cat.jpg" --pfm edge_sketch
draw edge_sketch_cathedral "$SRC/cathedral.jpg" --pfm edge_sketch --paper 297x210
draw edge_sketch_owl "$SRC/owl.jpg" --pfm edge_sketch
draw edge_sketch_owl_busy "$SRC/owl.jpg" --pfm edge_sketch -s busy=0.5
draw spiral_sawtooth_cat "$SRC/cat.jpg" --pfm spiral_sawtooth
draw patch_hatch_owl "$SRC/owl.jpg" --pfm patch_hatch
draw tsp_astronaut "$REF/face.jpg" --pfm tsp
draw triangles_astronaut "$REF/face.jpg" --pfm triangles
draw squiggle_santa "$REF/santa.jpg" --pfm squiggle
draw wavefront_santa "$REF/santa.jpg" --pfm wavefront
draw wavefront_cat_point "$SRC/cat.jpg" --pfm wavefront -s start=point -s centre_x=0.5 -s centre_y=0.6
draw flow_hatch_astronaut "$REF/face.jpg" --pfm flow_hatch
draw hatch_cathedral "$SRC/cathedral.jpg" --pfm hatch --paper 297x210
draw pen_and_ink_owl "$SRC/owl.jpg" --pfm pen_and_ink
draw pen_and_ink_cat "$SRC/cat.jpg" --pfm pen_and_ink
draw curve_pen_and_ink_cat "$SRC/cat.jpg" --pfm pen_and_ink -f curve:strength=0.5
draw auto_mix_hatch_cathedral "$SRC/cathedral.jpg" --pfm hatch --paper 297x210 -f channel_mix:filter=auto
draw guided_hatch_cathedral "$SRC/cathedral.jpg" --pfm hatch --paper 297x210 -f guided:radius=8,eps=0.02
draw relief_owl "$SRC/owl.jpg" --pfm relief -s depth=auto
draw relief_owl_detail0 "$SRC/owl.jpg" --pfm relief -s depth=auto -s detail=0
draw relief_cat "$SRC/cat.jpg" --pfm relief -s depth=auto
draw regions_cathedral "$SRC/cathedral.jpg" --pfm regions --paper 297x210
draw regions_owl "$SRC/owl.jpg" --pfm regions
draw regions_treatments_cathedral "$SRC/cathedral.jpg" --pfm regions --paper 297x210 -s "treatments=busy=flow_hatch,smooth=stipple"
draw regions_palette_sunflower "$SRC/sunflower.jpg" --palette stabilo_88 --pfm regions --paper 297x210

# Colour: the Stabilo 88 palette, one SVG layer per pen.
draw palette_sunflower "$SRC/sunflower.jpg" --palette stabilo_88 --pfm hatch --paper 297x210

# Portraits: the photo as it is, then with the background removed first.
draw portrait_direct "$REF/santa.jpg" --pfm pen_and_ink -s skin=auto
penpath cutout "$REF/santa.jpg" -o "$BUILD/santa_cutout.png" > /dev/null
draw portrait_cutout "$BUILD/santa_cutout.png" --pfm pen_and_ink -s skin=auto

# Background removed first: the same style with and without the cut-out
penpath cutout "$REF/face.jpg" -o "$BUILD/astronaut_cutout.png" --subject any > /dev/null
# Small photo, drawn as it is and upscaled first (cat_small.jpg: cat.jpg at 300 px, JPEG 35).
for pfm in flow_hatch pen_and_ink; do
  draw "small_cat_${pfm}_plain" "$SRC/cat_small.jpg" --pfm "$pfm"
  draw "small_cat_${pfm}_up" "$SRC/cat_small.jpg" --pfm "$pfm" --upscale
done
# Grainy photo, drawn as it is and denoised first (cat_noisy.jpg: cat.jpg with sigma-18 grain, JPEG 70).
draw noisy_cat_pen_and_ink_plain "$SRC/cat_noisy.jpg" --pfm pen_and_ink
draw noisy_cat_pen_and_ink_denoise "$SRC/cat_noisy.jpg" --pfm pen_and_ink -f denoise
penpath cutout "$SRC/owl.jpg" -o "$BUILD/owl_cutout.png" --subject any > /dev/null
draw background_density_owl "$SRC/owl.jpg" --pfm flow_hatch --background-density 0.5 --background-subject "$BUILD/owl_cutout.png"
draw background_pfm_owl_stipple "$SRC/owl.jpg" --pfm flow_hatch --background-pfm stipple --background-subject "$BUILD/owl_cutout.png"
draw background_pfm_owl_single "$SRC/owl.jpg" --pfm flow_hatch --background-pfm flow_hatch:single --background-density 0.5 --background-subject "$BUILD/owl_cutout.png"
draw background_gap_owl "$SRC/owl.jpg" --pfm flow_hatch --background-density 0.5 --background-gap 2 --background-subject "$BUILD/owl_cutout.png"
draw background_pen_owl "$SRC/owl.jpg" --pfm flow_hatch --background-pen "0.3,#8a8a8a" --background-density 0.5 --background-subject "$BUILD/owl_cutout.png"
draw subject_outline_owl "$SRC/owl.jpg" --pfm flow_hatch --background-pen "0.3,#8a8a8a" --background-density 0.5 --background-gap 2 --subject-outline --background-subject "$BUILD/owl_cutout.png"
penpath cutout "$SRC/sunflower.jpg" -o "$BUILD/sunflower_cutout.png" --subject any > /dev/null
draw pen_and_ink_astronaut "$REF/face.jpg" --pfm pen_and_ink -s skin=auto
draw cutout_pen_and_ink_astronaut "$BUILD/astronaut_cutout.png" --pfm pen_and_ink -s skin=auto
draw cutout_pen_and_ink_owl "$BUILD/owl_cutout.png" --pfm pen_and_ink
draw cutout_patch_hatch_owl "$BUILD/owl_cutout.png" --pfm patch_hatch
draw cutout_triangles_owl "$BUILD/owl_cutout.png" --pfm triangles
draw cutout_flow_hatch_astronaut "$BUILD/astronaut_cutout.png" --pfm flow_hatch

# Soft background: the scene kept, blurred and lighter
draw soft_background_owl "$SRC/owl.jpg" --pfm patch_hatch -f soft_background:mask=any
draw soft_background_owl_s03 "$SRC/owl.jpg" --pfm patch_hatch -f "soft_background:mask=any,strength=0.3"
draw soft_background_owl_s07 "$SRC/owl.jpg" --pfm patch_hatch -f "soft_background:mask=any,strength=0.7"
draw soft_background_owl_s04 "$SRC/owl.jpg" --pfm patch_hatch -f "soft_background:mask=any,strength=0.4"
draw flow_hatch_owl "$SRC/owl.jpg" --pfm flow_hatch
draw soft_background_owl_floor "$SRC/owl.jpg" --pfm flow_hatch -f "soft_background:mask=any,strength=0.8,contrast=0.5,floor=0.1"
draw soft_background_owl_s04_flat "$SRC/owl.jpg" --pfm patch_hatch -f "soft_background:mask=any,strength=0.4,contrast=0.2"
draw soft_background_astronaut "$REF/face.jpg" --pfm flow_hatch -f soft_background:mask=any
draw vignette_cathedral_bottom "$SRC/cathedral.jpg" --pfm hatch --paper 297x210 -f "vignette:mode=bottom,strength=0.85,inner=0.35,outer=0.9"
draw vignette_portrait_edges "$REF/santa.jpg" --pfm hatch -f "vignette:mode=edges,strength=0.8,inner=0.35,outer=0.9"
draw cutout_palette_sunflower "$BUILD/sunflower_cutout.png" --palette stabilo_88 --pfm hatch --paper 297x210

# Frames: ten small cards on one sheet.
frame() {
  local name=$1 spec=$2
  shift 2
  penpath convert "$SRC/owl.jpg" -o "$BUILD/frame_$name.svg" --pfm hatch --paper 105x148,6 -s seed=42 -q --frame "$spec" "$@"
  preview "$BUILD/frame_$name.svg" "$BUILD/frame_$name.png" 3.5
}
frame 0 plain
frame 1 rounded:lines=2
frame 2 cut:lines=2
frame 3 notched:lines=2
frame 4 oval:lines=2
frame 5 arch:lines=2
frame 6 band
frame 7 corners
frame 8 sketch:lines=2
frame 9 plain:lines=2 --text Owl --text-size 7 --text-at center,bottom --text-inset 0 --text-knockout 2
python3 - "$BUILD" "$OUT/frames_owl.png" <<'PY'
import sys
from pathlib import Path

from PIL import Image

cards = [Image.open(Path(sys.argv[1]) / f"frame_{n}.png").convert("L") for n in range(10)]
width, height = cards[0].size
sheet = Image.new("L", (5 * width + 40, 2 * height + 10), 160)
for index, card in enumerate(cards):
    sheet.paste(card, (index % 5 * (width + 10), index // 5 * (height + 10)))
sheet.resize((sheet.width * 3 // 4, sheet.height * 3 // 4), Image.Resampling.LANCZOS).save(
    sys.argv[2], optimize=True
)
PY

# From SVG to the machine: the owl through the generic G-code profile.
penpath gcode "$BUILD/pen_and_ink_owl.svg" --profile generic -o "$BUILD/pen_and_ink_owl.gcode" > /dev/null
preview "$BUILD/pen_and_ink_owl.gcode" "$OUT/gcode_owl.png"

# Pen width and colour: identical settings, only the pen changes.
for pen in fine medium bold; do
  penpath convert "$REF/photo.jpg" -o "$BUILD/pen_$pen.svg" --paper a4 --max-resolution 800 -s seed=42 -q --pen "$pen"
  preview "$BUILD/pen_$pen.svg" "docs/images/pens/pen_${pen}_plot.png" 3.2
done
penpath convert "$REF/photo.jpg" -o "$BUILD/pen_colour.svg" --paper a4 --max-resolution 800 -s seed=42 -q --pen "0.4,#E4002B"
preview "$BUILD/pen_colour.svg" docs/images/pens/pen_colour_plot.png

# Saved looks (styles).
for style in sketch outline; do
  penpath convert "$REF/photo.jpg" -o "$BUILD/style_$style.svg" --paper a4 --max-resolution 800 -s seed=42 -q --style "$style"
  preview "$BUILD/style_$style.svg" "docs/images/styles/style_${style}_plot.png"
done

# Spiral ring shapes on a landscape photo (190 x 190 mm, no margin).
for shape in circle cover ellipse; do
  penpath convert "$REF/photo.jpg" -o "$BUILD/spiral_$shape.svg" -s seed=42 -s shape=$shape --pfm spiral_sawtooth --paper 190x190,0 --pen 0.4 --dpi 96 --max-resolution 384 -q
  preview "$BUILD/spiral_$shape.svg" "docs/images/spiral-sawtooth/photo_$shape.png" 3
done
penpath convert "$REF/santa.jpg" -o "$BUILD/spiral_santa_circle.svg" -s seed=42 -s shape=circle --pfm spiral_sawtooth --paper 190x190,0 --pen 0.4 --dpi 96 --max-resolution 384 -q
preview "$BUILD/spiral_santa_circle.svg" docs/images/spiral-sawtooth/santa_circle.png 3

# Every style and preset side by side.
penpath compare "$REF/santa.jpg" -o docs/images/compare/contact_sheet.png 2> /dev/null
