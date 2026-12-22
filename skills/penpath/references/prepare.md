# Prepare the photo

Do only what the photo needs, and look at each result before you draw it.

## Contents

- [Busy background](#busy-background)
- [Crop to the subject](#crop-to-the-subject)
- [Something in the way](#something-in-the-way)
- [Small or blurry](#small-or-blurry)
- [Grainy](#grainy)
- [Flat, dark or low contrast](#flat-dark-or-low-contrast)
- [Depth](#depth)

## Busy background

Needs the `ml` extra. The transparent part is never drawn.

```bash
penpath cutout family.jpg
penpath cutout dog.jpg --subject any
```

- The default keeps **people only** and drops what they hold. Use
  `--subject any` for animals, objects, or a person with something in their
  hands.
- Wrong thing kept: point at the right one with `--point X,Y` (pixels from the
  photo's top left, repeatable), leave things out with `--exclude X,Y`, or frame
  it with `--box LEFT,TOP,RIGHT,BOTTOM`.
- Part of the subject gone (a stem, a tail): `--box` round all of it plus a
  `--point` on each part.
- **Check it with `--background white`** and another output name. Many viewers
  ignore transparency and show the whole photo, as if nothing was removed.

Draw the result (`family_cutout.png`) like any photo:

```bash
penpath convert family_cutout.png -o family-ink.svg --pfm pen_and_ink -s skin=auto
```

To keep some of the scene, use one of these on the original photo instead:

```bash
penpath convert dog.jpg -o dog.svg -f "soft_background:mask=any,strength=0.7,blur=6"
penpath convert family.jpg -o family.svg --pfm flow_hatch --background-density 0.5 --background-subject people
```

`soft_background` blurs and lightens the background. `--background-density`
draws it with fewer lines (`hatch`, `patch_hatch` and `flow_hatch` only). With
`pen_and_ink`, prefer the cut-out: it ranks tones, so a lighter background makes
its subject darker.

## Crop to the subject

A cut-out keeps the photo's full size, so a small subject stays small on the
page. `convert` has no crop option. This cuts a transparent cut-out to its
subject, with Pillow, which is installed with penpath:

```sh
python3 -c "from PIL import Image; im = Image.open('family_cutout.png'); im.crop(im.getbbox()).save('family_crop.png')"
```

For a portrait go closer still, to head and shoulders:
`im.crop((left, top, right, bottom))` takes pixels.

## Something in the way

`penpath erase` paints an object out and fills the hole (`ml` extra):
`penpath erase photo.jpg -o clean.png --point X,Y`, with the pixel on the object.

## Small or blurry

Under about 600 px on the long side, or a thumbnail saved from a chat (`ml`
extra, 5 MB model):

```bash
penpath convert thumbnail.jpg -o drawing.svg --pfm flow_hatch --upscale
```

It only acts when the photo is smaller than the working resolution.

## Grainy

Dim light or high ISO. No model needed, and clean photos stay nearly unchanged:

```bash
penpath convert photo.jpg -o clean.svg --pfm pen_and_ink -f denoise
```

## Flat, dark or low contrast

The tonal range is stretched automatically. When that isn't enough:

```bash
penpath convert photo.jpg -o levels.svg --auto-levels-clip 0.5
penpath convert photo.jpg -o curve.svg -f curve:strength=0.5
penpath convert photo.jpg -o shadows.svg -f "shadows_highlights:shadows=0.6,radius=30"
penpath convert photo.jpg -o local.svg -f clahe:clip_limit=0.02
```

Different colours that turn into the same grey (red flowers on green leaves):

```bash
penpath convert photo.jpg -o grey.svg -f channel_mix:filter=auto
```

To choose which colours turn dark: `channel_mix:filter=red` darkens blue skies
and green leaves, `green` darkens reds such as lips, `blue` darkens yellows.

## Depth

`relief` needs a depth map, and some other styles can use one. `depth=auto`
makes and caches it (`ml` extra, 99 MB model):

```bash
penpath convert face.jpg -o face.svg --pfm flow_hatch -f depth_fade:depth=auto
```
