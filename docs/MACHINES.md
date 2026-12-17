# Set up your machine

`penpath gcode` turns a reviewed SVG into G-code for one machine. Everything
machine-specific (bed, speeds, how the pen goes up and down, start and end
code, what happens at a pen change) lives in a **machine profile**, a short
YAML file. penpath ships a few to start from:

| Profile | For | Pen lift |
|---------|-----|----------|
| `marlin_pen` | Any Marlin 3D printer with a pen holder on the toolhead, G-code from the SD card | Z axis, with a landing ramp and a pause to set each pen |
| `servo` | A pen plotter with a servo or solenoid lift (GRBL, Marlin, ...) | `up_code` / `down_code` commands |
| `generic` | A plain Z-lift plotter with no offset; also handy for tests | Z axis |
| `aquila` | The Voxelab Aquila the project was tested on: a worked example of `marlin_pen` with measured numbers | Z axis |
| `laser_grbl` | A GRBL diode laser engraver: every pen is a beam power, all in one job (untested on hardware; see [LASER.md](LASER.md)) | Beam off (`M5`) / on (`M4 S{power}`) |

`penpath info profiles` lists them, with any of your own.

## 1. Copy a template

Pick the closest template and copy it into your profiles file under your own
name. Built-in templates keep their comments, which explain every value:

```sh
penpath info profile marlin_pen --as my_printer --save
# or, for a servo plotter
penpath info profile servo --as my_plotter --save
```

`--save` appends the copy to your user profiles file (creating the config
folder and file if needed) and prints where it went; leave it off to print the
entry instead. The file is `~/.config/penpath/profiles.yaml` on Linux,
`~/Library/Application Support/penpath/profiles.yaml` on macOS and
`%LOCALAPPDATA%\penpath\profiles.yaml` on Windows. Edit the copy and use it
with `--profile my_printer`. A profile of yours with a built-in's name replaces
the built-in. The full field reference is in
[CLI.md](CLI.md#machine-profile-format).

## 2. Bed and reach

- `bed.size_mm`: the bed (or drawing area) in mm.
- `bed.pen_offset_mm`: only for a pen mounted beside a nozzle. It is the pen tip
  minus the nozzle position: a pen 20 mm left of and 30 mm in front of the
  nozzle is `[-20, -30]`. Draw a small cross with a rough guess, jog the nozzle
  over the drawn cross and subtract; a few tenths of a millimetre only shift
  where the drawing lands.
- `bed.nozzle_range_mm`: where the toolhead may travel. With an offset, the pen
  can't reach the whole bed; penpath works out the area the pen can reach.
- `bed.margin_mm`: a safety distance kept inside that area (clips, magnets,
  tape). `penpath info profiles` shows it; `--margin` overrides it for one run.
- `bed.invert_y`: `true` when the machine's Y grows away from you (most
  printers and plotters), because SVG Y grows down the page.
- `bed.page.placement`: where the page goes when you give neither `--place` nor
  `--at`. `reachable_corner` puts it in the front-right corner of the usable
  area; `fixed` puts it at `origin_mm`.

## 3. Pen up and down

**Z-axis lift** (a printer with a pen holder, a Z plotter): set `z_up` and
`z_down`. A spring-loaded holder is much easier to tune: set `z_down` about
1 mm below the height where the pen just touches the paper.

The `marlin_pen` template adds three refinements that removed every ink dot in
testing:

- `z_touch`: the height where the pen touches the paper. Before each pen the
  plot stops with the head at `z_touch`; you slide the pen down until it
  touches the paper, tighten it and resume. That's why the template's heights
  work on any printer: the pen is set to them, not measured.
- `z_hover` and `ramp_mm`: the pen lands and lifts while moving, over
  `ramp_mm`, so it never stands still on the paper.
- `touch_xy_mm`: where the head waits while you set the pen; pick a spot off
  the drawing, or slide a scrap of paper under the tip.

**Servo or solenoid lift**: set `up_code` and `down_code` instead, for example
GRBL's spindle PWM (`M3 S30` / `M3 S90`) or Marlin's `M280 P0 S30` /
`M280 P0 S90`, each followed by a short dwell (`G4 P0.2`) so the pen settles.
Try both commands by hand before the first plot. The G-code marks each lift
with a `; penpath pen up` / `down` comment, which `penpath preview` follows.

**Laser**: a laser profile uses the same two commands to switch the beam off
and on, and adds a `laser` section with the power of each pen. Start from
`laser_grbl` and read [LASER.md](LASER.md), including its safety section.

## 4. Start, end and pen changes

- `gcode.start` and `gcode.end` are written verbatim (placeholders such as
  `{z_up}` and `{feed_z}` are filled). The `marlin_pen` start turns the heaters
  off, homes and lifts; its end lifts 30 mm and moves the head aside so the
  paper comes out clean. Add your bed-levelling command (for example
  `M420 S1`) if your printer has a saved mesh.
- `pen_change.steps` run before each pen (`mode: each`) or only between pens
  (`mode: between`). Steps move (`z`, `xy`), write a raw line, show a message
  (`M117`) or pause (`M0`). Check that your firmware resumes from the pause you
  use: on the Aquila `M0` works and `M25` never resumes. On a machine that lifts the
  pen with Z, do not lower to `z_touch` while the previous pen is still fitted: it
  would rest on the paper for the whole pause and leave a blot. Pause once with the
  head lifted ("take the old pen out"), then lower to `z_touch` and pause again (the
  built-in `aquila` and `marlin_pen` profiles do this).

**Home with no pen in the holder** on a printer with a probe: the probe can
trigger above the pen tip, so the pen would be pushed into the bed.

## 5. Check it before the first plot

```sh
penpath convert photo.jpg -o plot.svg --paper 150x150 -s seed=1
penpath gcode plot.svg --profile my_printer --frame --frame-pause -o plot.gcode
penpath preview plot.gcode -o plot.png
```

The preview shows the bed, the page and the ink as the G-code would draw them.
`--frame --frame-pause` draws a rectangle round the page first and pauses so
you can check the paper's position before the drawing starts. Start with one
pen, a small page and the pen barely touching the paper; then tune `z_down`,
the speeds and the margins.

For a complete, tested example on one printer, including its measured offset,
heights and the operator checklist, see [AQUILA.md](AQUILA.md).
