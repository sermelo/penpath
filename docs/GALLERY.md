# penpath gallery

Every drawing style on a photo that suits it, with the command that made it.
All pictures are simulated plots made by `penpath preview` at 2.86 px/mm, on A4
(landscape photos on 297 x 210 mm) with the default 0.3 mm pen, `-s seed=42`
and `--max-resolution 800`. [`examples/gallery/generate.sh`](../examples/gallery/generate.sh)
rebuilds every one of them from a repository checkout. The photos are public
domain or CC0: see [images/sources/README.md](images/sources/README.md) and
[the test fixtures](../tests/fixtures/images/reference/README.md).

The commands below are shortened to the options that matter; the script adds
`--paper a4 --max-resolution 800 -s seed=42`.

- [Drawing styles](#drawing-styles)
- [Remove the background first](#remove-the-background-first)
- [Colour](#colour)
- [Pens](#pens)
- [Saved looks](#saved-looks)
- [Frames](#frames)
- [From SVG to G-code](#from-svg-to-g-code)
- [Every style side by side](#every-style-side-by-side)

## Drawing styles

### `pen_and_ink`: engraving

| Photo | Drawing |
|:-----:|:-------:|
| ![Owl photo](images/sources/owl.jpg) | ![Owl drawn with pen_and_ink](images/gallery/pen_and_ink_owl.png) |

Crossing hatch families, each covering a share of the subject's darkest pixels,
so the lightest part stays paper whatever the exposure. Feature lines (eyes,
beak, feathers) are whole strokes. A white or removed background stays paper
and the subject gets an outline (see [Remove the background first](#remove-the-background-first)).

```bash
penpath convert owl.jpg -o owl.svg --pfm pen_and_ink
```

- Preset `pen_and_ink:bold`: darker, denser, hard-edged hatching.
- `-s skin=auto`: find skin by colour and keep faces light.
- `-s depth=auto` (needs the `ml` extra): bow the lines over the subject's forms.
- `-s shares=0.38,0.16,0.04`: how much of the subject each family covers.
- `-s busy=0.25`: drop the crowd of short marks on zips, knits and grass.

### `flow_hatch`: curved hatching

| Photo | Drawing |
|:-----:|:-------:|
| ![Astronaut photo](../tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn with flow_hatch](images/gallery/flow_hatch_astronaut.png) |

Lines follow the direction of the image's edges, so they wrap round faces,
fur and folds. Tone comes from line spacing and up to three crossing families,
worked out from the pen width.

```bash
penpath convert face.jpg -o face.svg --pfm flow_hatch
```

- Preset `flow_hatch:single`: one denser family, no crossing lines.
- `-s spacing=0.6`: tighter lines for more detail (longer plot).

### `sketch_lines`: sketchy strokes (the default)

| Photo | Drawing |
|:-----:|:-------:|
| ![Cathedral photo](images/sources/cathedral.jpg) | ![Cathedral drawn with sketch_lines](images/gallery/sketch_lines_cathedral.png) |

Free-angle strokes that search for the darkest path, calibrated for likeness.
Strong light stays paper, which suits buildings and high-contrast scenes.

```bash
penpath convert cathedral.jpg -o cathedral.svg --paper 297x210
```

- `-s line_density=0.5`: fewer, lighter strokes.
- `-s max_length=60`: longer strokes.
- `-s bridge_contrast=0.3`: no strokes across lighter areas (eyes and mouths
  become separate islands on a portrait).

### `hatch`: straight lines

| Photo | Drawing |
|:-----:|:-------:|
| ![Cathedral photo](images/sources/cathedral.jpg) | ![Cathedral drawn with hatch](images/gallery/hatch_cathedral.png) |

Straight parallel lines in four directions that join in as the tone darkens,
millimetre-spaced from the pen width. Clean and fast on architecture.

```bash
penpath convert cathedral.jpg -o cathedral.svg --pfm hatch --paper 297x210
```

- `-s angles=45,135 -s thresholds=0.25,0.5 -s join_runs=true`: two directions
  joined into zig-zags, far fewer pen lifts.
- `-s auto_thresholds=true`: fit the tone bands to a flat photo.

### `sketch_squares`: grid strokes

| Photo | Drawing |
|:-----:|:-------:|
| ![Santa photo](../tests/fixtures/images/reference/santa.jpg) | ![Santa drawn with sketch_squares](images/gallery/sketch_squares_santa.png) |

Short strokes locked to a grid: a textured, graphic look.

```bash
penpath convert santa.jpg -o santa.svg --pfm sketch_squares:crosshatch-grid
```

- Preset `sketch_squares:crosshatch-grid`: the grid turned to 0° with longer strokes.
- Preset `sketch_squares:clean`: strokes stop at light areas such as skin.

### `patch_hatch`: hand-drawn patches

| Photo | Drawing |
|:-----:|:-------:|
| ![Owl photo](images/sources/owl.jpg) | ![Owl drawn with patch_hatch](images/gallery/patch_hatch_owl.png) |

Cross-hatching in 4 - 10 mm patches, each with its own direction along the
local edges; darker tones add crossing layers. Suits feathers, foliage and
other texture.

```bash
penpath convert owl.jpg -o owl.svg --pfm patch_hatch
```

- `-s join_lines=true`: join each patch into zig-zags (about half the pen lifts,
  with visible patch borders).

### `contour`: outlines

| Photo | Drawing |
|:-----:|:-------:|
| ![Cat photo](images/sources/cat.jpg) | ![Cat drawn with contour](images/gallery/contour_cat.png) |

Clean outlines only: feature lines (eyes, nose, whiskers, folds) as whole
strokes, the edges of big dark areas, and the subject's outline when the
background is white or cut out. Very little ink, quick to plot.

```bash
penpath convert cat.jpg -o cat.svg --pfm contour:portrait
```

- Preset `contour:portrait`: fine feature lines, with fur and feathers thinned out (`busy=0.2`).
- Preset `contour:silhouette`: bold lines and big shapes only.
- More lines: `-s line_threshold=0.003`; fewer: `0.01`. More shape edges: `-s shape_levels=0.35,0.6`.

Rebuilt in 0.3.0; [before and after](images/contour/contour_before_after.png).

Sharpen the photo first for finer lines (the whiskers, the fur at the ears):

```bash
penpath convert cat.jpg -o cat.svg --pfm contour:portrait -f "kernel:name=unsharp,sigma=2,mix=1.5"
```

| Without | With the `kernel` unsharp mask |
|:-------:|:------------------------------:|
| ![Cat outlines](images/gallery/contour_cat.png) | ![Cat outlines after sharpening](images/gallery/kernel_contour_cat.png) |

The `kernel` filter also takes edge kernels (Laplacian, DoG, Sobel), emboss,
motion blur or a matrix of your own; in the
[comparison](images/kernel/kernel_comparison.png) only sharpening clearly
helps, and only line styles: edge kernels and emboss add busy darkness that
the tone styles hatch over.

Add the subject's form with depth contours: lines of equal depth over the
near subject, like the contour lines of a map (`-s depth=auto`, `ml` extra,
or a file from `penpath depth`). The cat's muzzle and head read as round.
`depth_levels` sets how many (default 16); where the depth is steep, as at
the outline, lines closer than `depth_gap` (1 mm) are left out instead of
piling up into a dark band. With `lines=false` and an empty `shape_levels`
only the depth contours are drawn, a topographic map of the subject.

```bash
penpath convert cat.jpg -o cat.svg --pfm contour -s depth=auto
penpath convert owl.jpg -o owl.svg --pfm contour -s depth=auto -s lines=false -s shape_levels= -s depth_levels=24
```

| Cat, outlines + depth contours | Owl, depth contours only |
|:---:|:---:|
| ![Cat outlines with lines of equal depth over its head](images/gallery/contour_depth_cat.png) | ![Owl drawn as a topographic map of its depth](images/gallery/contour_depth_owl.png) |

### `edge_sketch`: a quick notebook sketch

| Photo | Drawing |
|:-----:|:-------:|
| ![Cat photo](images/sources/cat.jpg) | ![Cat drawn as an edge sketch](images/gallery/edge_sketch_cat.png) |

Short, nearly straight strokes grown along the edges of the photo, strongest
edges first, the way you would sketch quickly in a notebook. Dark parts get
more strokes; light areas stay open. Between `contour` (whole outlines) and
`sketch_lines` (tone from dark paths): about 11 m of line and 1 300 pen lifts
on this A4 page. After [img2plot](https://github.com/evanfletcher42/img2plot)
(MIT).

```bash
penpath convert cat.jpg -o cat.svg --pfm edge_sketch
```

- `-s stop_ratio=0.25`: only the strongest edges, a sparser sketch; `0.1` for more.
- `-s min_length=4`: drop the short strokes, a looser look with less detail.
- `-s max_bend=40`: strokes follow curves further before they end.
- `-s local_contrast=true`: strokes in light areas too, as img2plot does (busier).
- `-s line_spacing=0.5`: strokes packed closer, darker.
- `-s busy=0.5`: fewer dashes on feathers, fur and leaves (edges whose
  direction keeps changing); outlines stay. Off by default because it also
  thins wanted texture such as stone and small facial features.

| Owl as it is | `-s busy=0.5` |
|:---:|:---:|
| ![Owl as an edge sketch, feathers full of dashes](images/gallery/edge_sketch_owl.png) | ![Owl as an edge sketch with busy=0.5, calmer feathers](images/gallery/edge_sketch_owl_busy.png) |

| Cathedral (`--paper 297x210`) |
|:---:|
| ![Cathedral drawn as an edge sketch](images/gallery/edge_sketch_cathedral.png) |

### `spiral_sawtooth`: one spiral

| Photo | Drawing |
|:-----:|:-------:|
| ![Cat photo](images/sources/cat.jpg) | ![Cat drawn as one spiral](images/gallery/spiral_sawtooth_cat.png) |

One continuous line spiralling out from the centre, with taller, tighter teeth
where the photo is darker. No pen lifts; best when the subject fills the frame.

```bash
penpath convert cat.jpg -o cat.svg --pfm spiral_sawtooth
```

- `-s shape=cover`: grow the rings into all four corners;
  `-s shape=ellipse`: stretch them to the photo's shape.
- `-s spiral_type=parabolic`: two opposed branches.
- `-s ring_spacing=4`: tighter rings for more detail.

| `shape=circle` (default) | `shape=cover` | `shape=ellipse` |
|:---:|:---:|:---:|
| ![Circle rings on the lake photo](images/spiral-sawtooth/photo_circle.png) | ![Rings grown into the corners](images/spiral-sawtooth/photo_cover.png) | ![Rings stretched to the photo](images/spiral-sawtooth/photo_ellipse.png) |

The same default circle on Santa: [santa_circle.png](images/spiral-sawtooth/santa_circle.png).

### `squiggle`: rows of waves

| Photo | Drawing |
|:-----:|:-------:|
| ![Santa photo](../tests/fixtures/images/reference/santa.jpg) | ![Santa drawn with squiggle](images/gallery/squiggle_santa.png) |

One wavy line per 2 mm row; the waves grow taller and tighter where the photo
is darker. Very few pen lifts, so it plots fast.

```bash
penpath convert santa.jpg -o santa.svg --pfm squiggle
```

- `-s angle=45`: diagonal rows.
- `-s line_spacing=1.5`: closer rows for more detail.

### `wavefront`: lines that bend round the subject

| Photo | From the left edge | From a point |
|:-----:|:------------------:|:------------:|
| ![Santa photo](../tests/fixtures/images/reference/santa.jpg) | ![Santa drawn with lines that start at the left edge](images/gallery/wavefront_santa.png) | ![A cat drawn with rings that spread from its nose](images/gallery/wavefront_cat_point.png) |

The lines start at one edge and travel over the page. Dark areas slow them
down, so they crowd together there, and open up again in the light. They never
cross and most run from one side of the page to the other, so there are few pen
lifts.

```bash
penpath convert santa.jpg -o santa.svg --pfm wavefront
penpath convert cat.jpg -o cat.svg --pfm wavefront -s start=point -s centre_x=0.5 -s centre_y=0.6
```

- `-s start=right` (or `top`, `bottom`): another direction. The side of a face
  that looks towards the start comes out clearest.
- `-s line_spacing=3`: more contrast. `-s tone_gamma=1`: darker middle tones.
- `-s smooth=1`: calmer lines with less detail.
- `-s skip_white=true`: leaves white paper empty, for a cut-out subject.
- With `--palette`, each pen starts at the next edge, so the colours cross.

### `tsp`: one single line

| Photo | Drawing |
|:-----:|:-------:|
| ![Astronaut photo](../tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn as one line](images/gallery/tsp_astronaut.png) |

Dots placed by darkness, then joined into one short tour through all of them.
One pen lift for the whole picture. Needs contrast: a bright subject on a dark
background reads best.

```bash
penpath convert face.jpg -o face.svg --pfm tsp
```

- Preset `tsp:fine`: dots 0.55 mm apart instead of 0.8 mm (more detail, longer plot).

### `triangles`: a triangle mesh

| Photo | Drawing |
|:-----:|:-------:|
| ![Astronaut photo](../tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn as a triangle mesh](images/gallery/triangles_astronaut.png) |

Dots placed by darkness, as in `tsp`, joined into triangles; every triangle
edge is drawn. Small, dense triangles read dark and large ones light, so a
light subject on a dark background shows as open triangles inside a dense
mesh. The edges are chained into long strokes (about 3 700 pen lifts and 84 m
of line on this A4 page), so plan a long plot.

```bash
penpath convert face.jpg -o face.svg --pfm triangles
```

- `-s point_spacing=1.5`: bigger triangles, a faster plot, less detail;
  `1.0` for more detail.
- `-s min_density=0.05`: smaller triangles in the light areas.
- `-s tone_gamma=3`: open up the mid tones.
- With the background removed it turns around: a dense subject on a sparse
  mesh.

| Owl, background removed first |
|:---:|
| ![Owl cut-out drawn as a triangle mesh](images/gallery/cutout_triangles_owl.png) |

### `relief`: the 3D shape as raised lines

| Photo | Drawing |
|:-----:|:-------:|
| ![Owl photo](images/sources/owl.jpg) | ![Owl drawn as raised ridgelines](images/gallery/relief_owl.png) |

Draws the subject's shape instead of its darkness: parallel lines run across
the page and each point is raised by how near it is, like a terrain seen from
the front. A line is hidden wherever a line in front of it already rose
higher, so the subject reads as a solid form whatever the photo's lighting or
colours. The height comes from a depth map: `depth=auto` makes one during
convert (needs the `ml` extra), or give a file from `penpath depth`. Long
strokes, few pen lifts: about 180 paths and 28 m of line on this A4 page.

```bash
penpath convert owl.jpg -o owl.svg --pfm relief -s depth=auto
```

- `-s detail=0`: the depth map's own smooth shape; `-s detail=2` shows more of
  the face and folds, and more texture.
- `-s height=12` / `-s spacing=1.5`: a flatter relief, or closer lines for
  more detail.
- `-s background=false`: only the raised subject, no flat lines around it.
- `-s angle=90`: vertical lines.
- `-s thin=0`: keep whiskers and twigs (they stand up as spikes).
- Without a depth map the darkness is the height (dark is raised): a plain
  brightness terrain, much weaker on photos.

| Owl, `detail=0` | Cat |
|:---:|:---:|
| ![Owl relief without the detail boost](images/gallery/relief_owl_detail0.png) | ![Cat drawn as raised ridgelines](images/gallery/relief_cat.png) |

The detail boost (left, the default `detail=1` above) brings out the eyes,
the beak and the feather layers; the cat's ears and muzzle stand out but its
eyes stay weak: a monocular depth map is smooth, so small features need the
photo's lines on top.

`-s lines=true` adds them: the photo's feature lines (found as in `contour`)
are raised onto the same surface as the ridgelines and hidden behind the
ridges in front of them, so the eyes sit on the form instead of floating over
it. With a depth map only the raised subject gets them. `line_threshold`
(default 0.02, smaller finds fainter lines), `line_min` and `busy` thin them
out on fur and feathers.

```bash
penpath convert cat.jpg -o cat.svg --pfm relief -s depth=auto -s lines=true
```

| Cat, `lines=true` | Owl, `lines=true` |
|:---:|:---:|
| ![Cat ridgelines with its eyes and whiskers drawn on the raised surface](images/gallery/relief_lines_cat.png) | ![Owl ridgelines with its eyes drawn on the raised surface](images/gallery/relief_lines_owl.png) |

### `regions`: each part in its own direction

| Photo | Drawing |
|:-----:|:-------:|
| ![Cathedral photo](images/sources/cathedral.jpg) | ![Cathedral with walls, windows and sky hatched in different directions](images/gallery/regions_cathedral.png) |

Splits the photo into parts by colour and hatches each part along its own
edges, the way an artist draws a wall along its stone courses and the windows
across them. Neighbouring parts with the same tone still separate, because
their lines run in different directions. Small dark parts (shadows) are filled solid, very light ones stay paper, and busy texture with
no direction (feathers, fur, leaves) is scribbled. Inside each part the
density still follows the photo's tone, and feature lines (eyes, mouths) are
drawn on top. Uses the colour photo, so it needs no extra and no model; about
10 s for an A4 page.

```bash
penpath convert cathedral.jpg -o cathedral.svg --pfm regions --paper 297x210
```

| Owl |
|:---:|
| ![Owl: feathers scribbled, branch and background hatched in other directions](images/gallery/regions_owl.png) |

With `--palette`, each pen's hatching turns by 30 degrees per palette position
(and shifts by a fraction of the spacing), so pens that share an angle
interleave between each other's lines instead of drawing on the same tracks;
the segmentation itself is shared. On the sunflower the yellow petals stay
recognizable, the green bracts and stem read, and the colours mix instead of
sitting on top of one another (issue #283).

| Sunflower (palette) |
|:---:|
| ![Sunflower in colour: petals, calyx and leaves hatched by coloured pens at turned angles](images/gallery/regions_palette_sunflower.png) |

```bash
penpath convert sunflower.jpg -o sunflower.svg --palette stabilo_88 --pfm regions --paper 297x210
```

On the owl the feathers are scribbled and the branch and background hatched at
other angles, so the bird stands out with no cut-out.

With a depth map (`-s depth=auto`, `ml` extra, or a file from `penpath
depth`) the depth also separates the parts: it joins the segmentation, parts
at clearly different depths (`depth_merge`, default 0.15 of the subject's
depth range) never form one element, and nearby calm areas at different
depths are turned apart. Below, without depth (left) the cat's soft white
face and the background are one calm area hatched in one direction; with
depth (right) the face is hatched upright against a level background. On the
cathedral the facade is unchanged and only the sky behind it turns.

```bash
penpath convert cat.jpg -o cat.svg --pfm regions -s depth=auto
```

![Cat in regions without and with a depth map: with depth the face is hatched apart from the background](images/gallery/regions_depth_cat.png)

![Owl before and after the scribble coverage fix (#282)](images/gallery/regions_owl_before_after.png)

A scribble covers the same pen-wide area its hatch replacement would: the
walk loops and crosses itself, which used to leave scribbled parts paler
than the photo while the hatched background around them matched it. Soft
photos benefit too (#277): parts with little edge energy are calm areas —
touching calm parts of similar tone share one direction and one hatch
phase, so a blurred background or a close-up face reads as a single calm
surface instead of blotchy patches, while textured parts keep their own
directions. The cat's face and background hatch one way now; its ears and
fur are still scribbled. The direction is the part's strongest edges, with
one exception: a large flat part whose own peak runs near-horizontal just
below `direction` keeps it, so the cathedral's lower wall is hatched along
its stone courses instead of following its pilasters (#276).

Windows (#278): the thin bars of a window (mullions, glazing bars) are lost
by the segmentation, which merges them into the panes. `regions` finds them
from their whole length, only where there are bars in two directions: light
bars are left as paper, dark ones are drawn as a line, the panes are hatched
across them and the window's outline is drawn as a solid frame band. A window that the
colour grouping cut into light and dark pieces is found as the hole in its
wall; with the colour photo the wall's own stone (the arch ring) is left out
and light panes that went to the wall are taken back by their colour. Below,
the cathedral's upper windows without (`-s thin=0`, top) and with them
(default, bottom). On this photo all eight windows show their grid at
default settings (#302): a dark window's bars are measured against a
contrast discounted for the candidate's brightness (the lower windows'
glass sits at grey 0.22, where their bars' detrended peaks are
0.028-0.047), growth stops a little past the outermost bars (no more
leaking over the vent box and railing beside two windows), and a grid
needs long bars and long unbroken pieces, which keeps pine branches,
the NASA patch and petal veins out. Lowering `thin_contrast` by hand
still finds fainter bars and more false windows (the flag on the
astronaut's suit). The owl, cat, sunflower, astronaut and lake get none
by default. About 1 s more on an A4 page.

![Cathedral upper windows in regions: without window bars scribbled patches, with them a grid of panes with a frame](images/gallery/regions_thin_cathedral.png)

Without the colour photo (`-s colour=`, or a black-and-white scan) light
panes are as light as the wall and are drawn into it, so a window is no hole
in its wall. Its bars are still there, packed closer than anywhere on a plain
wall: places dense with long straight runs are searched too, as long as they
are about as light as the wall round them (a dark tree against the sky is
not a window), and need six bars in one direction. Such a window's outline
is the hull of its own bars. Below, the grey cathedral before (top) and
after (bottom): the four upper windows that were scribbled now show their
panes and frame. Arch tops above the bars are left to the wall, and on a
black-and-white scan the dark arcade under the roof can pass as a window.
About 2 s more on a grey A4 page; colour photos are unchanged.

![Grey cathedral in regions: before, the upper windows are scribbled patches; after, four of them are framed grids of panes](images/gallery/regions_thin_cathedral_grey.png)

Sash windows (#317) have only one or two bars, too few for a grid. They are
found by their panes: two or more calm areas in line with a rail between
them, clearly lighter or darker than the frame or wall on every side. Stone
blocks line up too, but look like the wall they are part of. A frame that is
part light, part in shadow is enough when the same window is found again
nearby. A grid of
lines with busy "panes" is brick or timber framing, not a window, and is
drawn as wall. Small prints (A5) miss more windows than A4, and panes full of
reflections or diamond leading are still missed.

- `-s merge=20`: bigger elements, so more parts share a direction.
- `-s part_size=15`: fewer, larger parts; `-s part_size=3` keeps small ones.
- `-s smooth=0`: turn the calm-area sharing off (the old per-part directions).
- `-s smooth=1.5`: more parts count as calm (bigger calm areas).
- `-s direction=1.5`: more parts use their own edge direction (fewer free angles).
- `-s scribble=false`: hatch textured parts too.
- `-s thin=0`: no window bars or frames; `-s thin_contrast=0.025` finds fainter bars (and more false ones); `-s frames=false`: bars without the solid frame band; `-s frame_width=0`: the old single-line frame.
- `-s treatments=busy=flow_hatch,smooth=stipple`: hand parts of one kind to another style (#279) —
  busy texture (fur, foliage) drawn with curved `flow_hatch` lines instead of a scribble, calm areas
  (sky, soft backgrounds) dotted with `stipple` instead of calm hatching. Values are
  `PFM[:PRESET][@key=value,...]` (e.g. `smooth=stipple@dot_density=2`); the style draws the whole
  image and its strokes are clipped at each part's border, so a flow line bends across a border and
  stops at it. Kinds: `hatch`, `solid`, `blank`, `scribble`/`busy`, `smooth` (calm parts, wins over
  `hatch`). Mapping a kind to `regions` itself is refused.

![Cathedral with stippled sky (treatments, #279)](images/gallery/regions_treatments_cathedral.png)

```bash
penpath convert cathedral.jpg -o cathedral.svg --pfm regions --paper 297x210 -s "treatments=busy=flow_hatch,smooth=stipple"
```
- `-s lines=false`: no feature lines.
- `-s spacing=1.6`: lighter, more open hatching.

### `stipple`: dots

| Photo | Drawing |
|:-----:|:-------:|
| ![Lake photo](../tests/fixtures/images/reference/photo.jpg) | ![Lake drawn with stipple](images/gallery/stipple_lake.png) |

Dots spread by darkness: soft tone with no line direction at all.

```bash
penpath convert photo.jpg -o lake.svg --pfm stipple --paper 297x210
```

- Preset `stipple:fine`: smaller, denser dots.
- `-s dot_shape=circle` or `-s dot_shape=tap`: rings, or a pen tap in place.

## Small or blurry photos: upscale first

A small photo (a thumbnail, a picture saved from a chat) draws blurred, and its
JPEG blocks become stray marks. `--upscale` enlarges it 4x first with a small
local model, Real-ESRGAN `realesr-general-x4v3` (BSD-3-Clause, 5 MB, about
2 s; optional `ml` extra), which sharpens edges and cleans JPEG artifacts. It
only runs when the photo is smaller than penpath's working resolution
(`--upscale=always` to force it), and the drawing keeps its size on paper.
The cat below is a 250x300 px JPEG at quality 35:

```bash
penpath convert cat_small.jpg -o cat.svg --pfm flow_hatch --upscale
penpath upscale cat_small.jpg            # or just the bigger photo: cat_small_x4.png
```

| Style | Drawn as it is | `--upscale` |
|:-----:|:--------------:|:-----------:|
| `flow_hatch` | ![Small cat photo in flow_hatch, blurred eyes](images/gallery/small_cat_flow_hatch_plain.png) | ![Small cat photo upscaled first, in flow_hatch](images/gallery/small_cat_flow_hatch_up.png) |
| `pen_and_ink` | ![Small cat photo in pen_and_ink](images/gallery/small_cat_pen_and_ink_plain.png) | ![Small cat photo upscaled first, in pen_and_ink](images/gallery/small_cat_pen_and_ink_up.png) |

## Grainy photos: denoise first

Grain from a phone in dim light or a high-ISO camera turns into scattered specks
and scribbles in the line styles (`pen_and_ink`, `contour`, `edge_sketch`).
`-f denoise` removes it before drawing, with no model and in a few seconds. It
measures the noise in the photo and filters only as much as it finds, so a clean
photo comes out nearly unchanged and fur and feathers keep their texture.
`strength=2` also flattens fine texture. The cat below is `cat.jpg` with added
grain (sigma 18 of 255) saved as a JPEG at quality 70:

```bash
penpath convert cat_noisy.jpg -o cat.svg --pfm pen_and_ink -f denoise
```

| Clean photo | Grainy photo | Grainy photo, `-f denoise` |
|:-----------:|:------------:|:--------------------------:|
| ![Clean cat photo in pen_and_ink](images/gallery/pen_and_ink_cat.png) | ![Grainy cat photo in pen_and_ink: specks over the white fur](images/gallery/noisy_cat_pen_and_ink_plain.png) | ![Grainy cat photo denoised first, in pen_and_ink: clean again](images/gallery/noisy_cat_pen_and_ink_denoise.png) |

## Remove the background first

For most photos this helps more than any setting. `penpath cutout` removes the
background on your computer (optional `ml` extra): the default model is made
for people and keeps only people; `--subject any` finds any main subject,
including what a person holds (the astronaut's helmet). The transparent part
stays paper, and `pen_and_ink` gives the subject an outline. For people,
`-s skin=auto` keeps the face light and draws the features as whole lines.
Each row is the same style and settings, with and without the cut-out.

| Photo | Drawn as it is | Background removed first |
|:-----:|:--------------:|:------------------------:|
| ![Astronaut photo](../tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn with the background](images/gallery/pen_and_ink_astronaut.png) | ![Astronaut drawn after penpath cutout](images/gallery/cutout_pen_and_ink_astronaut.png) |
| ![Santa photo](../tests/fixtures/images/reference/santa.jpg) | ![Santa drawn with the background](images/gallery/portrait_direct.png) | ![Santa drawn after penpath cutout](images/gallery/portrait_cutout.png) |
| ![Owl photo](images/sources/owl.jpg) | ![Owl in pen_and_ink with the branches](images/gallery/pen_and_ink_owl.png) | ![Owl in pen_and_ink after penpath cutout](images/gallery/cutout_pen_and_ink_owl.png) |
| ![Owl photo](images/sources/owl.jpg) | ![Owl in patch_hatch with the branches](images/gallery/patch_hatch_owl.png) | ![Owl in patch_hatch after penpath cutout](images/gallery/cutout_patch_hatch_owl.png) |
| ![Sunflower photo](images/sources/sunflower.jpg) | ![Sunflower in colour with the leaves](images/gallery/palette_sunflower.png) | ![Sunflower in colour after penpath cutout](images/gallery/cutout_palette_sunflower.png) |

```bash
penpath cutout face.jpg -o astronaut_cutout.png --subject any
penpath convert astronaut_cutout.png -o astronaut.svg --pfm pen_and_ink -s skin=auto
penpath cutout owl.jpg -o owl_cutout.png --subject any
penpath convert owl_cutout.png -o owl.svg --pfm patch_hatch
```

When neither model keeps the right thing, point at it: `--point X,Y` (pixels
from the photo's top left) keeps the object there, more points join objects,
`--exclude X,Y` leaves things out and `--box` frames the object. Here one point
on the helmet keeps only the helmet; a second point on the suit adds the
astronaut.

| One point: the helmet | Two points: astronaut and helmet |
|:---------------------:|:--------------------------------:|
| ![Only the helmet, cut out with one point and drawn in pen_and_ink](images/gallery/cutout_point_helmet_astronaut.png) | ![The astronaut and his helmet, cut out with two points](images/gallery/cutout_point_both_astronaut.png) |

```bash
penpath cutout face.jpg -o helmet.png --point 160,750
penpath cutout face.jpg -o astronaut.png --point 440,500 --point 160,750
penpath convert astronaut.png -o astronaut.svg --pfm pen_and_ink -s skin=auto
```

The opposite, keeping the scene but not one thing in it: `penpath erase`
paints the object out with plausible background (LaMa, a local model) before
the photo is drawn. Here one point on the helmet removes it; the moon and the
table carry on behind it.

| Photo | Drawn as it is | Helmet erased first |
|:-----:|:--------------:|:-------------------:|
| ![Astronaut photo](../tests/fixtures/images/reference/face.jpg) | ![Astronaut drawn with the helmet](images/gallery/pen_and_ink_astronaut.png) | ![Astronaut drawn after penpath erase removed the helmet](images/gallery/erase_pen_and_ink_astronaut.png) |

```bash
penpath erase face.jpg -o no_helmet.png --point 160,750
penpath convert no_helmet.png -o astronaut.svg --pfm pen_and_ink -s skin=auto
```

### Or keep it soft

The `soft_background` filter keeps the background but blurs it (fewer short
marks) and lightens it (less ink), like a photo with a shallow depth of field.
The subject mask comes from the same model as `penpath cutout`.

| Drawn as it is | Soft background | Background removed |
|:--------------:|:---------------:|:------------------:|
| ![Owl in patch_hatch with the branches](images/gallery/patch_hatch_owl.png) | ![Owl in patch_hatch with a soft background](images/gallery/soft_background_owl.png) | ![Owl in patch_hatch after penpath cutout](images/gallery/cutout_patch_hatch_owl.png) |
| ![Astronaut in flow_hatch with the background](images/gallery/flow_hatch_astronaut.png) | ![Astronaut in flow_hatch with a soft background](images/gallery/soft_background_astronaut.png) | ![Astronaut in flow_hatch after penpath cutout](images/gallery/cutout_flow_hatch_astronaut.png) |

```bash
penpath convert owl.jpg -o owl.svg --pfm patch_hatch -f soft_background:mask=any
penpath convert face.jpg -o astronaut.svg --pfm flow_hatch -f soft_background:mask=any
penpath convert owl.jpg -o owl.svg --pfm patch_hatch -f "soft_background:mask=any,strength=0.7"
penpath convert owl.jpg -o owl.svg --pfm patch_hatch -f "soft_background:mask=any,strength=0.4,contrast=0.2"
penpath convert owl.jpg -o owl.svg --pfm flow_hatch -f "soft_background:mask=any,strength=0.8,contrast=0.5,floor=0.1"
```

Strength sets how much lighter the background is, and so how few lines it gets
(owl in `patch_hatch`, 119 m of line without the filter):

| Low (`strength=0.3`) | Medium (`strength=0.5`, default) | High (`strength=0.7`) |
|:--------------------:|:--------------------------------:|:---------------------:|
| ![Owl with a slightly lighter background](images/gallery/soft_background_owl_s03.png) | ![Owl with a lighter background](images/gallery/soft_background_owl.png) | ![Owl with a faint background](images/gallery/soft_background_owl_s07.png) |
| 86 m of line | 78 m | 54 m |

Above about 0.75 `patch_hatch` leaves the background blank, the same as removing it.

**Less dense, never blank.** At a high `strength` most styles drop the
lightest tones to blank paper. `floor` keeps a lowest darkness so the
background stays drawn, only sparser. With `flow_hatch` the owl's background
becomes a few flowing lines (69 m of line instead of 133 m):

| `flow_hatch` as it is | `strength=0.8,contrast=0.5,floor=0.1` |
|:---------------------:|:-------------------------------------:|
| ![Owl in flow_hatch with the branches](images/gallery/flow_hatch_owl.png) | ![Owl in flow_hatch with a sparse background](images/gallery/soft_background_owl_floor.png) |

`contrast` (default 1 = unchanged) flattens the background towards its average
tone: the branches and blotches become one even texture. It keeps the average,
so it saves no ink by itself; combine it with `strength`. Owl at `strength=0.4`:

| `contrast=1` (default) | `contrast=0.2` |
|:----------------------:|:--------------:|
| ![Owl with a lighter background, contrast kept](images/gallery/soft_background_owl_s04.png) | ![Owl with a lighter, flat background](images/gallery/soft_background_owl_s04_flat.png) |

### Or draw it with fewer lines

`--background-density 0.5` keeps the background's tones but draws it with
about half the lines: the background is drawn as if with a pen twice as wide,
so `flow_hatch`, `patch_hatch` and `hatch` space their lines further apart.
The subject comes from the cut-out model (`--background-subject any`, the
default, or `people`; `ml` extra) or a mask file. The owl goes from 133 m to
82 m of line:

```bash
penpath convert owl.jpg -o owl.svg --pfm flow_hatch --background-density 0.5
```

| `flow_hatch` as it is | `--background-density 0.5` |
|:---------------------:|:--------------------------:|
| ![Owl in flow_hatch with the branches](images/gallery/flow_hatch_owl.png) | ![Owl in flow_hatch with a sparser background](images/gallery/background_density_owl.png) |

Unlike `soft_background` it doesn't change the picture, so it works the same
whatever the style's tone mapping. With `patch_hatch` the background loses
whole hatch layers rather than spacing them out. Much below 0.5 the lightest
background tones can go blank; it combines with `soft_background`.

### Or in another style

`--background-pfm` draws the background in another style, with its default
settings or a preset, while the subject keeps the main one. Stipple dots
behind flowing lines make the owl stand out most; a single direction of flow
lines at half density gives a calm backdrop. With `--background-density`
the density applies to the background style, so that one must be `hatch`,
`patch_hatch` or `flow_hatch`:

```bash
penpath convert owl.jpg -o owl.svg --pfm flow_hatch --background-pfm stipple
penpath convert owl.jpg -o owl.svg --pfm flow_hatch --background-pfm flow_hatch:single --background-density 0.5
```

| `--background-pfm stipple` | `--background-pfm flow_hatch:single --background-density 0.5` |
|:--------------------------:|:-------------------------------------------------------------:|
| ![Owl in flow_hatch on a stippled background](images/gallery/background_pfm_owl_stipple.png) | ![Owl in flow_hatch on single-direction flow lines](images/gallery/background_pfm_owl_single.png) |

`--background-gap 2` leaves 2 mm of paper between the subject and the
background, a white halo that separates them (it works on its own too):

| `--background-density 0.5` | `--background-density 0.5 --background-gap 2` |
|:--------------------------:|:----------------------------------------------:|
| ![Owl in flow_hatch with a sparser background](images/gallery/background_density_owl.png) | ![Owl in flow_hatch with a white band round it](images/gallery/background_gap_owl.png) |

### Or with another pen, and an outline

`--background-pen` draws the background with a second pen, in its own SVG
layer (a pen change on the plotter), for example a grey or a light colour
behind a black subject. `--subject-outline` draws the subject's smoothed
silhouette with the main pen, which closes the edge after a gap. Both work
with one pen (`--pen`), not with `--palette`:

```bash
penpath convert owl.jpg -o owl.svg --pfm flow_hatch --background-pen "0.3,#8a8a8a" --background-density 0.5
penpath convert owl.jpg -o owl.svg --pfm flow_hatch --background-pen "0.3,#8a8a8a" --background-density 0.5 --background-gap 2 --subject-outline
```

| `--background-pen "0.3,#8a8a8a" --background-density 0.5` | `... --background-gap 2 --subject-outline` |
|:----------------------------------------------------------:|:------------------------------------------:|
| ![Owl in black flow_hatch on a grey background](images/gallery/background_pen_owl.png) | ![Owl outlined, with a white band and a grey background](images/gallery/subject_outline_owl.png) |

`strength` (default 0.5) sets how much lighter, `blur` (default 3 px) how much
calmer. It works best with styles that draw absolute tone (`hatch`,
`patch_hatch`, `flow_hatch`, `stipple`): `pen_and_ink` ranks tones within the
picture, so a lighter background makes it draw the subject darker.

It helps least when the subject already fills the frame (the cat close-up:
the cut-out keeps 82% of it) or when the background is the picture
(landscapes, buildings).

## Adjust the tones first

Photo-editing filters run before the drawing style, with `-f` (they chain in
order; put `channel_mix` first):

```bash
penpath convert cat.jpg -o cat.svg --pfm pen_and_ink -f curve:strength=0.5
```

| Without | With an S-curve (`curve:strength=0.5`) |
|:-------:|:--------------------------------------:|
| ![Cat in pen_and_ink](images/gallery/pen_and_ink_cat.png) | ![Cat in pen_and_ink after an S-curve](images/gallery/curve_pen_and_ink_cat.png) |

- `curve:strength=0.5`: more mid-tone contrast (negative: flatter). The one
  that changes drawings most: punchier fur, whiskers and petals.
- `shadows_highlights:shadows=0.6`: opens up dark regions while their detail
  keeps its contrast; helps the cat's fur, flattens an already dark photo
  like the owl.
- `levels:black=30,white=220,gamma=1.3`: black and white points and a
  mid-tone gamma. The automatic linear stretch (`--auto-equalize`, on by
  default) undoes the points, so use the gamma, or `--no-auto-equalize`.
- `channel_mix:filter=red` (also `orange`, `yellow`, `green`, `blue`, or
  `red=,green=,blue=` weights): colour to grey like a filter in
  black-and-white photography; a red filter darkens blue skies and lightens
  skin.
- `channel_mix:filter=auto`: penpath picks the weights so that colours that
  differ stay different in grey. On the cathedral it takes the blue channel:
  the sky goes blank and the building stands against the paper. Add
  `strength=0.5` to stay halfway to the usual grey (the cat's blue eyes turn
  light at full strength).
- `guided:radius=8,eps=0.02`: smooths grain and texture away while edges
  stay, so `hatch` draws calm walls instead of specks. It also smooths fur
  and whiskers away: use it on buildings and skies, not on animals.

| Without | `channel_mix:filter=auto` | `guided:radius=8,eps=0.02` |
|:-------:|:-------------------------:|:--------------------------:|
| ![Cathedral in hatch](images/gallery/hatch_cathedral.png) | ![Cathedral in hatch with the automatic colour-to-grey mix: blank sky](images/gallery/auto_mix_hatch_cathedral.png) | ![Cathedral in hatch after guided smoothing: calm walls](images/gallery/guided_hatch_cathedral.png) |

Side by side: [levels, curve and shadows](images/tone/tone_comparison.png),
[colour to grey](images/tone/colour_to_grey_comparison.png),
[guided smoothing](images/tone/guided_comparison.png).

## Shade by the 3D form

The `shade` filter lights the subject's depth map like a plaster cast and adds
that shading to the photo's tones: the side of each form turned away from the
light (top left by default) gets denser lines and the lit side thinner ones, so
faces, helmets and heads look round even in a flatly lit photo. Flat parts and
the background keep the photo's tones. It needs a depth map (`depth=auto` makes
one with the `ml` extra) and works with every style.

```bash
penpath convert face.jpg -o astronaut.svg --pfm flow_hatch -f shade:depth=auto
penpath convert cat.jpg -o cat.svg --pfm flow_hatch -f shade:depth=auto
```

| Without | With `shade:depth=auto` |
|:-------:|:-----------------------:|
| ![Astronaut in flow_hatch](images/gallery/flow_hatch_astronaut.png) | ![Astronaut in flow_hatch shaded by depth: rounder face and helmet](images/gallery/shade_flow_hatch_astronaut.png) |
| ![Cat in flow_hatch](images/gallery/flow_hatch_cat.png) | ![Cat in flow_hatch shaded by depth: lit left cheek, shaded right side](images/gallery/shade_flow_hatch_cat.png) |
| ![Owl in flow_hatch](images/gallery/flow_hatch_owl.png) | ![Owl in flow_hatch shaded by depth: shaded right side of the head and wings](images/gallery/shade_flow_hatch_owl.png) |

- `strength=0.5` for a subtler effect, up to 2 for a strong one.
- `azimuth=` moves the light (compass degrees on the page: 0 top, 90 right,
  315 top left), `elevation=` lowers it (stronger shading).
- `form=` is the size of the largest forms shaded (share of the long side,
  default 0.15): the depth's tilt over larger distances is taken out, so a face
  turned away is not shaded on one whole side. `form=0` keeps it.
- The depth map's own detail sets what can be shaded: `penpath depth --tiles`
  finds more of a small face's form (pass the file as `depth=`).

## Colour

`--palette stabilo_88` splits the photo across twelve Stabilo Point 88 colours.
Each used pen becomes one SVG layer, drawn light to dark with black last.

| Photo | Drawing |
|:-----:|:-------:|
| ![Sunflower photo](images/sources/sunflower.jpg) | ![Sunflower drawn with a set of coloured pens](images/gallery/palette_sunflower.png) |

```bash
penpath convert sunflower.jpg -o sunflower.svg --palette stabilo_88 --pfm hatch --paper 297x210
```

Colours are mixed like printed inks: the petals are yellow with orange, the
dark leaves green with black. `--palette-split nearest` gives every pixel a
single pen instead (the look before penpath 0.3.0: flatter, paler areas). With
the background removed first the flower stands alone
([before and after](#remove-the-background-first)).

`penpath info palette-match sunflower.jpg` shows which pens the split uses and
how much of the photo each one gets. A single pen can carry its own colour
too: `--pen "0.4,#E4002B"` ([result](images/pens/pen_colour_plot.png)).

### One pen plus a colour accent

`--colour-pen` keeps the picture in one pen and its style, and moves only the
part near another pen's colour to that pen: Santa's red hat and suit go to a
red pen, everything else stays black. The region is found by colour (hue near
the pen's, deep enough), with skin left out; nothing is redrawn, so the tones
match across the two pens.

| Photo | Drawing |
|:-----:|:-------:|
| ![Santa photo](../tests/fixtures/images/reference/santa.jpg) | ![Santa in flow_hatch: black, with the red hat and suit in a red pen](images/gallery/colour_pen_santa.png) |

```bash
penpath convert santa.jpg -o santa.svg --pfm flow_hatch --skin auto --colour-pen "0.4,#E4002B" --paper a5
```

With `--background-pen` too, the subject, the background and the colour
region each get their own pen.

## Pens

The default `sketch_lines` drawing with only the pen changed (`--pen fine`,
`medium`, `bold`: 0.3, 0.5 and 0.8 mm). Sketch Lines draws the same strokes
whatever the pen, so a wider pen fills the dark areas in; the hatching styles
(`hatch`, `flow_hatch`, `patch_hatch`, `pen_and_ink`, `squiggle`, `tsp`) work
out their line spacing from the pen width instead. Previews at 3.2 px/mm.

| `fine` (0.3 mm) | `medium` (0.5 mm) | `bold` (0.8 mm) |
|:---:|:---:|:---:|
| ![0.3 mm pen](images/pens/pen_fine_plot.png) | ![0.5 mm pen](images/pens/pen_medium_plot.png) | ![0.8 mm pen](images/pens/pen_bold_plot.png) |

## Saved looks

`--style outline` draws the photo's edges first, then a light tone pass;
`--style sketch` is the default.

| `--style sketch` | `--style outline` |
|:---:|:---:|
| ![sketch look](images/styles/style_sketch_plot.png) | ![outline look](images/styles/style_outline_plot.png) |

## Frames

`--frame` finishes a drawing like a card or a framed print. The picture is made
smaller to fit inside, and `oval` and `arch` clip it to their shape.

```bash
penpath convert owl.jpg -o owl.svg --pfm hatch --frame rounded:lines=2
penpath convert owl.jpg -o owl.svg --pfm hatch --frame plain:lines=2 --text Owl --text-at center,bottom --text-inset 0 --text-knockout 2
```

![The owl in ten frames: plain, rounded, cut, notched, oval, arch, band, corners, sketch, and a double line with a caption in it](images/gallery/frames_owl.png)

From the top left: `plain`, `rounded`, `cut`, `notched` and `oval`, then `arch`,
`band`, `corners`, `sketch` and `plain` with a caption in its line. All but
`plain`, `band` and `corners` use `lines=2`. `gap`, `size`, `padding` and
`--frame-pen` change them further ([reference](CLI.md#frames)).

## From SVG to G-code

`penpath preview` renders G-code too, with the bed and page outline, so you can
check the file the machine will run:

```bash
penpath gcode owl.svg --profile generic -o owl.gcode
penpath preview owl.gcode -o owl_gcode.png
```

![The owl as G-code on the generic profile's bed](images/gallery/gcode_owl.png)

## Every style side by side

`penpath compare santa.jpg -o sheet.png` draws every style and preset on one
labelled contact sheet. The tiles are small, so use it to shortlist styles,
then convert full size.

![Every style and preset on the Santa photo](images/compare/contact_sheet.png)
