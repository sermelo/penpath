# G-code for a machine

You can't see the machine. **Never invent bed sizes, pen offsets, Z heights or
servo positions: ask the user, or let them measure.** Never send G-code to a
machine yourself; write the file and let the user start the plot.

## Pick a profile

```bash
penpath info profiles
```

| Profile | Machine |
|---------|---------|
| `marlin_pen` | Marlin 3D printer with a pen holder: Z lift, a pause to set each pen |
| `servo` | Pen plotter with a servo or solenoid lift |
| `generic` | Plain plotter that lifts the pen with Z, and time estimates. **Not for a 3D printer**: it homes and draws at Z0 with no pause to fit the first pen |
| `aquila` | One measured Voxelab Aquila; an example, not a general profile |
| `laser_grbl` | GRBL diode laser, untested on hardware. Read penpath's `docs/LASER.md` with the user first |
| `vplotter` | V-plotter (polargraph) on X/Y firmware, untested on hardware. Read "V-plotters" in penpath's `docs/MACHINES.md` with the user first |

"A Marlin plotter" can mean either of the first two: ask whether Z or a servo
lifts the pen.

Apart from the user's own profiles, these are templates. Copy one, then edit
the copy with the user's measured bed, offset and heights:

```sh
penpath info profile marlin_pen --as my_printer --save
```

It prints the file it wrote to. penpath's
[docs/MACHINES.md](https://github.com/sermelo/penpath/blob/main/docs/MACHINES.md)
explains every value and how to measure it.

## Write it and check it

```bash
penpath gcode drawing.svg --profile marlin_pen -o plot.gcode
penpath preview plot.gcode -o plot_gcode.png
```

- Look at the preview: the page must be inside the bed, with nothing cut off.
- Read the summary on stderr: placement in mm, pen lifts and estimated time.
- **"fitted with scale ..." means that the drawing was shrunk** because it was
  larger than the reachable area. The `marlin_pen` template reaches 200 x 200
  mm: an A4 drawing doesn't fit, nor does `--frame` round an A5 landscape page.
  Tell the user, or draw it again with a smaller
  `--paper`, which keeps the line spacing right for the pen.
- `--place center` or `--at X,Y` places the page on the bed.
- `--frame --frame-pause` draws the page's outline first and pauses, so the user
  can check the paper's position.

```bash
penpath gcode drawing.svg --profile marlin_pen --place center --frame --frame-pause -o framed.gcode
```

## Before the first plot, remind the user

- 3D printer: cold hotend, home before the pen is fitted, tape or magnets
  outside the drawing.
- Watch the first plot, with a hand near the power switch.
- Try a small, quick drawing first (`contour` on `--paper a5`).
