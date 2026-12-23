# Drawing styles

`--pfm NAME` or `--pfm NAME:PRESET`. The defaults are each style's best general
look, so start without `-s`. `penpath info pfm NAME` lists every setting.

Line length, pen lifts and plot time are for one A4 photo of an owl with a
0.3 mm pen on the `generic` profile (50 mm/s). Use them to compare styles: a
darker photo takes longer, and a 3D printer takes 2 to 4 times as long, most of
all with many lifts.

| Style | Good for | Line, lifts, plot time | Presets | Worth changing |
|-------|----------|---------------|---------|----------------|
| `pen_and_ink` | People and animals with a clear subject, best cut out | 33 m, 3800, 18 min | `bold` | `skin=auto`, `skin_share` for more or less face shading, `busy=0.25` |
| `flow_hatch` | Faces, fur, folds | 133 m, 6600, 57 min | `single` (no crossing lines) | `spacing=0.6` finer |
| `sketch_lines` (default) | Buildings, strong light | 153 m, 1300, 54 min | `default` | `line_density=0.5` lighter, `bridge_contrast=0.3` |
| `hatch` | Architecture, graphic images | 146 m, 7400, 63 min | | `join_runs=true` fewer lifts, `auto_thresholds=true` |
| `sketch_squares` | Portraits with a textured, graphic look | 136 m, 800, 47 min | `clean`, `crosshatch-grid` | `bridge_contrast=0.3` |
| `patch_hatch` | Feathers, foliage, texture | 119 m, 14100, 66 min | | `join_lines=true` about half the lifts |
| `regions` | Buildings, pictures made of clear parts | 153 m, 10800, 71 min | | `merge=20` bigger parts, `scribble=false` |
| `contour` | Animals, faces, simple shapes: outlines only | 11 m, 1700, 7 min | `portrait`, `silhouette` | `line_threshold=0.003` more lines, `0.01` fewer |
| `edge_sketch` | Clear edges: a quick notebook sketch | 14 m, 3000, 11 min | | `min_length=4` looser, `busy=0.5` for fur and leaves |
| `stipple` | Landscapes, soft tones: marks that gather in the dark | 16 m, 10000, 25 min | `fine` | |
| `squiggle` | Portraits with clear light and dark | 68 m, 140, 23 min | | `line_spacing=1.5` more detail |
| `wavefront` | Portraits, simple shapes with strong light and dark: lines that sweep from one edge and bend round the subject | 86 m, 360, 29 min | | `start=right`/`top`/`point` when the lines hide a face, `line_spacing=3` more contrast |
| `spiral_sawtooth` | A face or animal that fills the frame | 68 m, 0, 23 min | | `ring_spacing=4` more detail, `shape=cover` |
| `tsp` | High contrast: the whole picture as one line | 37 m, 0, 12 min | `fine` | |
| `triangles` | A light subject on dark, or a cut-out | 100 m, 4200, 42 min | | `point_spacing=1.5` faster |
| `relief` | A clear 3D shape: raised parallel lines | 28 m, 180, about 10 min | | `depth=auto` (needed, `ml` extra), `lines=true` for eyes |

## Examples

```bash
penpath convert photo.jpg -o ink.svg --pfm pen_and_ink -s skin=auto -s seed=42
penpath convert photo.jpg -o lines.svg --pfm contour:portrait
penpath convert photo.jpg -o parts.svg --pfm regions -s merge=20 -s seed=42
penpath convert photo.jpg -o spiral.svg --pfm spiral_sawtooth -s ring_spacing=4
penpath info pfm flow_hatch
```

## Paper and pen

```bash
penpath convert photo.jpg -o small.svg --paper a5 --margin 10
penpath convert photo.jpg -o wide.svg --paper 297x210 --pen 0.5
penpath info papers
penpath info pens
```

- `--paper` takes a preset or `WIDTHxHEIGHT` in mm. The photo is fitted inside
  the margins; `--fit fill` crops it to fill them.
- `--pen` takes a preset (`fine` 0.3 mm, `medium` 0.5, `bold` 0.8) or
  `WIDTH[,COLOUR]`. Give the real pen's width: the hatching styles work out
  their spacing from it, so the preview matches the plot.
- Smaller paper is drawn from a smaller copy of the photo. `--no-downscale` uses
  every pixel; it is slower.
- Detail depends on paper size divided by pen width. A 0.8 mm pen on A6 can't
  show a face; use a finer pen or larger paper.

## Captions

```bash
penpath convert photo.jpg -o card.svg --text "Hello" --text-size 10 --text-at center,bottom --text-knockout 2
```

## Project file

A project file keeps the photo, settings, paper and pen together, so a result
can be drawn again and changed. Paths are relative to the folder you run
penpath in.

```yaml
version: 1
image:
  path: "photo.jpg"
  filters:
    steps:
      - name: denoise
        kwargs: {}
pfm:
  pfm_type: flow_hatch
  settings:
    seed: 42
paper:
  name: a4
  width_mm: 210
  height_mm: 297
pen:
  name: fine
  width_mm: 0.3
  color: "#000000"
output_path: "drawing.svg"
```

Run it with `penpath convert --project FILE`.
