# Laser engraving

penpath's drawings are lines, and lines are what a laser engraver burns in
**line** (vector, score) mode. Hatching, stipple, spirals, one-line TSP tours
and triangle meshes are classic laser engraving styles too. This page covers
two ways to get a penpath SVG onto a diode laser (xTool, Ortur, Sculpfun,
Atomstack, a laser module on a CNC or 3D printer):

1. Import the SVG into your laser software (LightBurn, LaserGRBL, xTool
   Creative Space) and engrave it there. Nothing new is needed from penpath.
2. Write the G-code with penpath's `laser_grbl` profile and send it to a GRBL
   laser yourself.

> **Untested on real hardware.** Neither way has been tried on a laser yet
> (issue #252 tracks the physical test). The profile writes standard GRBL
> laser-mode G-code, but start small, on scrap, with low power, and watch it.

Read the [safety](#safety) section before the first burn.

## 1. Import the SVG into your laser software

penpath's SVG is in millimetres, with one Inkscape layer per pen.

- **LightBurn**: File > Import. Check that the size matches the page (Edit >
  Settings > Import: SVG in mm; if it comes in scaled, the DPI setting is
  wrong). Each pen layer arrives in its own colour; set each colour layer to
  **Line** mode with its own speed and power. Darker pens get more power or
  less speed. Leave "Fill" off: penpath has already drawn the shading as lines.
- **LaserGRBL**: File > Open the SVG, choose **vector** import (not raster),
  set the size in mm and the speed and power (`S`) for the whole job. LaserGRBL
  imports all layers as one job; for one power per pen, convert with one pen,
  or use the `laser_grbl` profile below.
- **xTool Creative Space**: import the SVG, set the processing type of each
  layer to **Score** (lines), not Engrave (fill), and set power and speed per
  layer.

Make the drawing with a palette to get several greys in one job: each pen is a
layer, and each layer gets its own power.

```sh
penpath convert photo.jpg -o plot.svg --paper 150x150 --palette-split nearest \
  --palette "light=0.15,#aaaaaa;mid=0.15,#666666;dark=0.15,#000000"
```

`--palette-split nearest` gives each pixel the pen nearest its tone; the
default `mix` split is made for coloured inks.

## 2. The `laser_grbl` profile

`penpath gcode --profile laser_grbl` writes G-code for a GRBL laser in laser
mode:

- the beam is switched off (`M5`) before every travel move and on with
  `M4 S<power>` (dynamic power, so corners and slow-downs don't burn darker)
  before each line;
- every SVG layer (palette pen) gets its own power, from the pen's colour (a
  darker pen burns harder) or set by name, and optionally its own speed: the
  pens become greys in **one job**, with no pauses and no pen changes;
- it never moves Z (add one focus move to `gcode.start` if your machine needs
  it);
- the job ends with the beam off and the head back at X0 Y0.

```sh
penpath info profile laser_grbl --as my_laser --save
penpath gcode plot.svg --profile my_laser -o plot.gcode
penpath preview plot.gcode -o plot.png
```

`--save` appends the profile to your user profiles file and prints its path;
leave it off to print the entry instead.

A short excerpt (a grey `#888888` layer, then a black one):

```gcode
; penpath gcode profile=laser_grbl page=150.000x150.000 ... lift=laser s_max=1000
; GRBL laser mode required: send $32=1 once before the first job
; never leave the laser unattended; goggles for its wavelength on
G21
G90
M5
; layer 1/2 pen=light
; layer 1/2 light: power 34.5% (S345), F1200
; penpath pen up
M5
G0 X10.000 Y90.000 F6000
; penpath pen down
M4 S345
G1 X20.000 Y90.000 F1200
...
; layer 2/2 pen=dark
; layer 2/2 dark: power 60.0% (S600), F1200
...
; penpath pen up
M5
M5
G0 X0 Y0 F6000
```

### Set it up

- **Laser mode**: send `$32=1` to GRBL once (it is stored). Without it GRBL
  treats the laser as a spindle and stops at every `M4`/`M5`, leaving dots.
- **`laser.s_max`**: GRBL's `$30`, the `S` value for full power (usually
  1000; some firmwares use 255).
- **`laser.power_pct`**: `[lightest, darkest]`, in percent of `s_max` (each
  above 0 and at most 100, lightest not above darkest). A black pen burns at
  the second value, a white one at the first, and any other colour in
  between by its lightness (CIE L*): `#888888` is a little under half way. A
  layer whose colour is unknown burns at the darkest power.
- **`laser.pens`**: optional entries by SVG layer name (the pen name), each with
  `power_pct` and/or `draw_mm_s`, for example
  `stabilo_88_black: {power_pct: 70, draw_mm_s: 15}`. `power_pct` replaces
  the colour rule for that layer; `draw_mm_s` replaces `feed.draw_mm_s`.
  A layer's `S` is `round(s_max * power / 100)`; every layer's power is written
  in a comment at its start.
- **`bed.size_mm`**: your work area. The template puts the page's lower-left
  corner at the machine origin (`placement: fixed`, `origin_mm: [0, 0]`);
  use `--place` or `--at` to move it.
- **`pen.up_code` / `pen.down_code`**: `M5` and `M4 S{power}`. `{power}` is
  required in `down_code`; use `M3 S{power}` for constant power.

The placeholders `{power}` (the `S` value), `{power_pct}` and `{s_max}` work
in every code block of a profile with a `laser` section; `{feed_draw}` is the
layer's own speed. Using them in a profile without `laser` is an error, and so
are a power of 0 or above 100, a lightest power above the darkest, a power
that rounds to `S0`, Z heights or `z` pen-change steps in a laser profile, and
a `down_code` without `{power}`.
`penpath gcode` stops with a message that names the key.

`--frame` burns the frame at its pen's power. To check the position without
burning, use your laser's own framing button or a low-power test instead.

## Styles that suit a laser

A diode laser's line (kerf) is about 0.08 to 0.2 mm wide, much finer than a
pen. Tell penpath with a thin pen (`--pen 0.15`) and use a finer spacing, or
the picture comes out pale.

| Style | Notes |
|-------|-------|
| `hatch` | Straight, even lines; lower `spacing` (for example `-s spacing=0.4`). |
| `stipple` | Keep `dot_shape` at `dash` or `circle`. A `tap` dot has no motion, so `M4` burns nothing there. |
| `spiral_sawtooth` | One continuous line, no beam switching. |
| `tsp` | One continuous line through weighted dots. |
| `triangles` | A light mesh of straight lines. |
| `contour` | Outlines only; fast and clean. |
| `edge_sketch` | Short strokes along edges. |

Styles with dense cross-hatching (`sketch_lines`, `pen_and_ink`,
`patch_hatch`) work too, but every crossing gets burned twice.

## Overburn

Energy adds up where lines cross, overlap or start and stop, so those spots
come out darker, and paper or thin card can burn through. To keep it even:

- prefer styles with few crossings (above), and fewer layers on top of each
  other;
- use `M4` (dynamic power), not `M3`, so the beam weakens as the head slows;
- test the powers on a scrap of the same material first: wood, cardboard,
  leather and anodised aluminium all react differently.

penpath does not yet warn about overlapping lines (a follow-up in #252).

## Safety

A laser engraver can blind you and can start a fire. Before every job:

- **Eye protection**: wear goggles rated for your laser's wavelength (OD
  printed on them for, say, 445 nm for a blue diode). Anyone else in the room
  too. Sunglasses do not protect.
- **Ventilation**: burning wood, card and leather makes smoke and fumes; extract
  them outdoors. Never cut or engrave PVC or vinyl (chlorine gas).
- **Never leave it unattended**, not even for a minute. Keep a fire
  extinguisher or fire blanket at hand.
- **Paper burns**: paper and thin card catch fire easily. Use low power, high
  speed, and watch it.
- **Check the G-code first**: `penpath preview` it, and make sure the beam is
  off (`M5`) before any travel and at the end.
- Follow your machine's manual; it wins over this page.
