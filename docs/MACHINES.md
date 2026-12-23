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
| `vplotter` | A V-plotter (polargraph): a pen hung from two cords (untested on hardware; see [V-plotters](#v-plotters)) | `up_code` / `down_code` commands |

`penpath info profiles` lists them, with any of your own.

## Answer questions

The easiest way. For a 3D printer with a pen holder, a pen plotter or a
V-plotter:

```sh
penpath machine new
```

In the desktop app, choose *File > Set up a machine...* for
[the same questions with a picture](GUI.md#set-up-your-machine).

It asks a few questions, says how to find each answer and writes the profile
with the right commands for your firmware. At the end it lists the values you
didn't give, which are penpath's defaults, and what to do before the first
plot. Not sure about the pen's offset from the nozzle? Press Enter: the
[test drawing](#test-the-machine) measures it. To change an answer later:

```sh
penpath machine edit my_printer --set margin=15
```

The machine may answer some questions itself. With the program you use to talk
to it, send `M115` (Marlin, Klipper) or `$$` (GRBL, FluidNC). Then paste what it
answers (in the app: **Paste a report...** on the first page), or give a text
file with it instead of `-`:

```sh
penpath machine new --report -
```

| Firmware | What the report settles |
|----------|-------------------------|
| Marlin | the firmware; the bed size, if its build reports it |
| Klipper | the firmware |
| GRBL, FluidNC | whether it homes; the size, if soft limits (`$20`) are on. Include the line the machine sends when it starts, which says which of the two it is |

Each machine is one file, `machines/my_printer.yaml` in the same folder as
`profiles.yaml` (see below). It holds your answers and the profile made from
them. You can change the profile by hand; `machine edit` then asks before it
replaces your changes. To remove a machine, delete its file. All the options
are in [CLI.md](CLI.md#penpath-machine--set-up-your-own-machine).

The commands for each firmware come from its source code and documentation;
they have not been tried on every machine. Go through
[the checks before the first plot](#5-check-it-before-the-first-plot).

### Test the machine

Two small G-code files check a machine before the first real plot. They work
with any profile except a laser's, also one written by hand.

```sh
penpath machine test my_printer --lifted   # writes my_printer_lifted.gcode
penpath machine test my_printer            # writes my_printer_test.gcode
```

1. **Lifted.** The head goes once round the drawing area with the pen up. Run
   it without a pen, ready to stop the machine: nothing may touch the machine's
   ends, clips or cables.
2. **Drawing.** Run the second file with a pen and paper. It draws 100 x 100 mm
   in the middle of the drawing area: a frame, a square with both diagonals, a
   cross, and an arrow with "UP". On a V-plotter a larger one shows more:
   `--size 400x300`.

| What you see | What to change |
|--------------|----------------|
| "UP" is upside down or mirrored | The corner where X0 Y0 is (`origin`), or which way Y grows (`y_away`) |
| The square isn't the size penpath says | The firmware's steps per mm; on a V-plotter, first the distance between the motors |
| The diagonals of the square differ | The axes aren't square to each other; on a V-plotter, the motors' positions |
| Thin lines between the shapes | The pen doesn't go up enough: `servo_up` or `z_up`, or a longer `pen_wait` |
| Faint or missing lines | The pen doesn't go down enough: `servo_down`, `z_down` or `pen_press` |

**The pen's offset on a 3D printer.** The first drawing lands beside where it
should, because the pen isn't where the nozzle is; use a sheet that is large
enough. Then take the pen out, home the printer, move the nozzle over the middle
of the cross without touching the paper, and read X and Y on the printer's
screen:

```sh
penpath machine offset my_printer my_printer_test.gcode --nozzle 116.3,64.4
```

penpath works out the offset and saves it. Use the file you plotted: it holds
where the nozzle was when it drew the cross.

The rest of this page is for writing or changing a profile by hand, and for
lasers, which the questions don't cover.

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
Marlin's `M280` doesn't wait for the moves before it, so put `M400` on the line above.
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
- `gcode.pause_code` is the command that stops the job until you resume it:
  `M0 {message}` on Marlin (the default), a plain `M0` on GRBL and FluidNC, which
  reject text after it. Klipper has no `M0` and would draw on without stopping:
  use `PAUSE_BASE` with Mainsail's or Fluidd's macros, whose `PAUSE` parks the head,
  or `PAUSE` without them.
- `pen_change.steps` run before each pen (`mode: each`) or only between pens
  (`mode: between`). Steps move (`z`, `xy`), write a raw line, show a message
  (`M117`) or pause (`gcode.pause_code`). Check that your firmware resumes from the pause you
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

[The test drawing](#test-the-machine) checks the machine itself; this checks a
drawing. The preview shows the bed, the page and the ink as the G-code would draw them.
`--frame --frame-pause` draws a rectangle round the page first and pauses so
you can check the paper's position before the drawing starts. Start with one
pen, a small page and the pen barely touching the paper; then tune `z_down`,
the speeds and the margins.

## V-plotters

A V-plotter (polargraph) hangs the pen from two cords, each wound by a motor at
a top corner of the board. Start from the `vplotter` template. **It has not been
tried on a real machine yet**; the numbers in it are for an imaginary board with
the motors 1 m apart.

It is for firmware that takes ordinary X/Y G-code and works out the cord lengths
itself:

- **Marlin** built with `POLARGRAPH`. `M665 L R T B` tells it the left, right,
  top and bottom of its work area. Marlin takes the motors to be at the top left
  and top right corners of that area, so give their positions seen from the
  pen's start: for the template, `M665 L-500 R500 T200 B-600`.
- **FluidNC** with the `WallPlotter` kinematics: `left_anchor_x`,
  `left_anchor_y`, `right_anchor_x` and `right_anchor_y` are the motors, again
  seen from the start (`-500`, `200`, `500`, `200` for the template). Change the
  template's Marlin pen commands too: FluidNC counts `G4 P` in seconds, so
  `G4 P300` would wait five minutes at every pen lift. Use for example `M3 S30`
  and `G4 P0.3`, and `pause_code: M0`.

Firmware that wants cord lengths or steps (the Polargraph server, many Arduino
sketches) is not supported.

All positions in the profile are measured from the **bottom left corner of the
drawing area**, X to the right and Y up:

- `bed.size_mm`: the area to draw in, not the whole board.
- `bed.pen_offset_mm`: where the pen hangs when you start. These machines
  have no end stops, so hang the pen on a mark at that spot before switching on; it
  becomes `X0 Y0`, and the plot ends there.
- `vplotter.left_motor_mm`, `vplotter.right_motor_mm`: where each cord leaves its
  motor, usually outside the area (`[-200, 800]` is 200 mm to its left and
  800 mm above its bottom edge).
- `vplotter.segment_mm`: the firmware moves in straight lines of *cord length*,
  which bow on the paper. penpath cuts every line into pieces this long. On the
  template's board a 200 mm line written as one move could be 12 mm off in the middle;
  5 mm pieces are 0.01 mm off.
- `vplotter.cord_tension`: the least and most each cord may pull, in weights of
  the gondola. Near the top the cords are almost flat and pull hard; low down at
  one side the far cord hangs nearly loose and the pen swings. penpath refuses a
  profile whose area breaks these limits and says where. Lower the area's top
  edge, or make it narrower. The defaults (`[0.2, 1.5]`) are a cautious guess, not a
  measured limit.

Keep the speeds low, because the gondola swings, and prefer styles that
hardly lift the pen: `spiral_sawtooth`, `tsp` or `squiggle`. For the first plot, draw a large square
with both diagonals: bent sides or unequal diagonals mean the motor
positions are off.

For a complete, tested example on one printer, including its measured offset,
heights and the operator checklist, see [AQUILA.md](AQUILA.md).
