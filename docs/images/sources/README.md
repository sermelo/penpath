# Example photos

The source photos for the [gallery](../../GALLERY.md) and the README pictures.
Each one is public domain or CC0, downloaded from Wikimedia Commons as the
1280 px thumbnail, then scaled to at most 900 px on the long side and saved as
JPEG at quality 85 with Pillow. The other gallery sources (the astronaut, the
lake, Santa and the Christmas tree) are test fixtures, recorded in
[tests/fixtures/images/reference/README.md](../../../tests/fixtures/images/reference/README.md)
and [tests/fixtures/images/colour/README.md](../../../tests/fixtures/images/colour/README.md).

| File | What it is | Size (px) | Source | Licence | Author |
|------|------------|-----------|--------|---------|--------|
| `cat.jpg` | Tabby kitten with blue eyes, close up | 749x900 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Tabby_cat_with_blue_eyes-3336579.jpg) (from Pixabay) | CC0 | AdinaVoicu |
| `cat_small.jpg` | `cat.jpg` made small and blocky for the upscaling example: 300 px long side (Lanczos), JPEG quality 35 | 250x300 | `cat.jpg` above | CC0 | AdinaVoicu |
| `cat_noisy.jpg` | `cat.jpg` with camera-like grain for the denoise example: Gaussian noise sigma 18 (of 255) on luma and 8 on chroma (YCbCr, NumPy seed 270), JPEG quality 70 | 749x900 | `cat.jpg` above | CC0 | AdinaVoicu |
| `owl.jpg` | Northern spotted owl on a branch | 607x900 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Northern_Spotted_Owl.USFWS.jpg) | Public domain (US Fish and Wildlife Service) | John and Karen Hollingsworth, USFWS |
| `cathedral.jpg` | South wall of Speyer Cathedral, arched windows | 900x675 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:South_facade_of_the_Speyer_Cathedral_(9).jpg) | CC0 | Immanuel Giel |
| `sunflower.jpg` | Sunflower head hanging down, green leaves | 900x628 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Sunflower_head_2015_G1.jpg) | Public domain | George Chernilevsky |
| `girl_with_a_pearl_earring.jpg` | Close-up crop source: Johannes Vermeer, *Girl with a Pearl Earring* (c. 1665), Mauritshuis | 960x1137 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:1665_Girl_with_a_Pearl_Earring.jpg) | Public domain | Johannes Vermeer (painting); Wikimedia Commons scan |
| `bokeh_christmas_lights.jpg` | Bokeh Christmas lights, cropped to a cluster for the `--points` gallery before/after | 960x640 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Bokeh_the_lights_of_Christmas_(Unsplash).jpg) / [Unsplash](https://unsplash.com/photos/FQ5N5gb9Cao) | CC0 1.0 | Clem Onojeghuo |

| `olive_tree.jpg` | Several-centuries-old olive tree at the Esporão estate, Reguengos de Monsaraz; used for the `hue` filter test and gallery | 960x684 | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Olive_tree.jpg) | Public domain | João Correia |

The app's help (`src/penpath/gui/assets/help/`, made by `scripts/help_pictures.py`)
shows drawings of `owl.jpg`, `cat.jpg` and `girl_with_a_pearl_earring.jpg`.

CC0 and public-domain works need no attribution; the authors are named anyway.
