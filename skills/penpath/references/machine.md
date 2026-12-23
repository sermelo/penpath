# G-code for a machine

You can't see the machine. **Never invent bed sizes, pen offsets, Z heights or
servo positions: ask the user, or let them measure.** Never send G-code to a
machine yourself; write the file and let the user start the plot.

## Which machine?

```bash
penpath info profiles
```

If the user already has a profile for their machine, it is in this list: use it.
If not, make one from their answers ([below](#set-up-the-users-machine)).
The rest of the list comes with penpath:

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

These are starting points and examples, not the user's machine.

## Set up the user's machine

For a 3D printer with a pen holder, a pen plotter or a V-plotter. (Not for a
laser: see the end of this section.)

### 1. Get the questions

As JSON, with the text, the help, the choices and the default of each:

```bash
penpath machine questions --type printer --json
```

The types are `printer`, `plotter` and `vplotter`. The answers decide what
comes next, so ask for the list again with what you know until nothing with
`"required": true` is open:

```bash
penpath machine questions --type plotter --set firmware=grbl --set lift=servo --json
```

### 2. Ask the user

In plain words and a few at a time, starting with the kind of machine and its
firmware. Pass on the help: it says how to find each answer. A default is fine
for a speed or a margin. For a fact about the machine (its size, where X0 Y0 is,
the servo's positions, the pen's offset), ask; if the user doesn't know, leave
it out. **Don't fill in a guess or a number from the web**: what you leave out
is listed as a default, what you make up is saved as the user's own answer.

If the user can talk to the machine from a computer, it answers some questions
itself. They send `M115` (Marlin, Klipper) or `$$` (GRBL, FluidNC, with the line
it sends when it starts) and give you the text. Save it to a file and add
`--report FILE` to the command in step 3, without `--set` for what it settles.
It prints what it used and what it left out.

### 3. Save it

```bash
penpath machine new --set type=printer --set firmware=marlin --set bed=220x220 --as my_printer
```

Something missing or wrong is an error (exit code 2) that names the
question. Tell the user what it prints: the defaults it used and what to do
before the first plot.

### 4. Test it, before any real drawing

```bash
penpath machine test my_printer --lifted -o lifted.gcode
penpath machine test my_printer -o test.gcode
```

The user runs `lifted.gcode` first, without a pen and ready to stop the
machine, then `test.gcode` with pen and paper. Ask what they see and compare
it with what the command says to look for; a photo of the drawing helps.

### 5. On a 3D printer, measure the pen's offset

The user takes the pen out, homes the printer, moves the nozzle over the middle
of the drawn cross and tells you the X and Y on its screen:

```bash
penpath machine offset my_printer test.gcode --nozzle 116.3,64.4
```

### Later

To change an answer, for example when the lines are too faint:

```bash
penpath machine edit my_printer --set pen_press=1.5
```

`edit` refuses to undo changes the user made in the file by hand. Don't add
`--force` without asking them.

If penpath doesn't know `machine`, it is an older version: update it. For a
laser, or another machine that the questions don't fit, copy the closest
template and edit the copy with the user's measured values. The command prints
the file it wrote to:

```sh
penpath info profile laser_grbl --as my_laser --save
```

penpath's
[docs/MACHINES.md](https://github.com/sermelo/penpath/blob/main/docs/MACHINES.md)
explains every value, how to measure it and what each fault in the test drawing
means.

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

`penpath gcode` says so when a fact about the user's machine is still a default.
Ask them for it then.

## Before the first plot, remind the user

- 3D printer: cold hotend, home before the pen is fitted, tape or magnets
  outside the drawing.
- Watch the first plot, with a hand near the power switch.
- After the test drawing, start with a small, quick one (`contour` on `--paper a5`).
