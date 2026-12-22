# Colour

A plotter draws one pen at a time. Every pen is its own SVG layer and one pen
change on the machine, drawn light to dark. Fewer pens usually look better and
are quicker to plot. Use the colours the user owns; ask if you don't know.

## A set of pens

```bash
penpath info palettes
penpath info palette-match photo.jpg
penpath convert photo.jpg -o colour.svg --palette stabilo_88 --pfm hatch -s seed=42
```

Give the user's own pens as `name=width,#hex` separated by `;`:

```bash
penpath convert photo.jpg -o own.svg --palette "red=0.4,#E4002B;blue=0.4,#1B4C9E;black=0.4,#000000" --pfm hatch
```

- Colours are mixed like printed inks: up to two colour pens plus black. For
  flat artwork, `--palette-split nearest` gives each area one pen.
- Dull photo: `--saturation 1.5`, or `--palette-adapt`.
- Paper that shows as ink, or pale colours that vanish: `--background-threshold`
  (higher masks more), or `--no-background`.
- The hatching styles suit colour best. Cut the subject out first.

## One pen plus an accent

Keep the drawing black and move only what is near a colour to a second pen (a
red hat, a yellow flower):

```bash
penpath convert photo.jpg -o accent.svg --pfm flow_hatch --colour-pen "0.4,#E4002B"
```

## A second pen for the background

`--background-pen "0.3,#8a8a8a"` draws the background in its own pen (`ml`
extra, or give a mask with `--background-subject PATH`).

## Before you hand it over

Preview the SVG: the image shows every pen's colour. `penpath gcode` prints the
number of layers. Tell the user which pens to load, in what order.
