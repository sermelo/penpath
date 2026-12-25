# The penpath desktop app

`penpath gui` is a window for going from a photo to a plot-ready drawing with
no command line. Each change you make becomes a step in a tree, so you can go
back to any step, branch from it, draw several versions side by side, keep the
best one and export it as SVG or G-code.

The GUI is new (first version). Everything it makes can be
reproduced from the command line: an exported project file runs with
`penpath convert --project`, and the GUI's session folders also work with
`penpath session`. Every menu, button and option is listed in the
[CLI reference](CLI.md#penpath-gui--desktop-app-optional-gui-extra-early).

![The penpath window: history on the left, the drawing in the middle, the Inspector on the right, the variants below](images/gui/main_window.png)

## Install and start

### Download the app

From version 0.5.0 the [Releases page](https://github.com/sermelo/penpath/releases)
has penpath as an app that needs no Python. It brings everything, except the
small models behind *Cut out*, *Erase* and *Upscale*, which are downloaded the
first time a step needs one.

The apps are **not signed** (that costs money every year), so the system warns
the first time you open one. Only continue with a file from the page above;
`SHA256SUMS.txt` there lists each file's checksum.

| OS | File | First start |
|---|---|---|
| Windows (64-bit) | `penpath-...-windows-x64-setup.exe` | "Windows protected your PC": *More info*, then *Run anyway*. It installs for your user only, no administrator needed, with a Start menu entry. |
| macOS (Apple silicon) | `penpath-...-macos-arm64.dmg` | Open it and drag penpath to *Applications*. Open penpath once; when macOS refuses, go to *System Settings > Privacy & Security*, scroll down and choose *Open Anyway*. |
| Linux (64-bit, Ubuntu 22.04 or as new) | `penpath-...-linux-x86_64.AppImage` | Make it executable (`chmod +x penpath-*.AppImage`) and double-click it. If it complains about FUSE, start it with `--appimage-extract-and-run`. |

On an Intel Mac or an ARM Linux computer, use pip (below).

To update, download the new version and install it over the old one. The app is
also the command line: `penpath-cli.exe` in the installation folder on Windows,
`penpath.app/Contents/MacOS/penpath` on macOS, and the AppImage itself on Linux
take the same commands as `penpath` in the [CLI guide](CLI.md).

### With pip

The GUI is an optional extra. Like penpath itself it needs Python 3.11 to
3.13 (3.14 waits for vpype).

```bash
python3 -m pip install "penpath[gui,ml]"
penpath gui
```

- `gui` adds PySide6 (Qt for Python, LGPL), plus the Inter and Hanken Grotesk
  fonts (SIL OFL).
- `ml` adds the small local models behind *Cut out*, *Erase*, *Upscale* and
  the depth filters. The models are downloaded the first time a step needs
  one; the GUI asks first and shows the name, size and licence.

`penpath gui` without the extra prints what to install and exits.

| OS | Notes |
|---|---|
| Linux | A minimal install may lack Qt's system libraries. On Debian/Ubuntu: `sudo apt install libegl1 libxkbcommon0`. |
| macOS | Install Python from python.org. Apple silicon and Intel Macs both work, with `ml` too. |
| Windows | Install Python from python.org, then `py -m pip install "penpath[gui,ml]"`. |

To try changes that aren't released yet, see
[Install the latest version from the repository](../README.md#install-the-latest-version-from-the-repository).

You can also open something straight away:

```bash
penpath gui owl.jpg            # a photo: starts a new session
penpath gui owl.penpath        # a saved session folder
penpath gui owl_plot.svg       # look at a drawing (SVG or penpath G-code), layer by layer
```

Without a path, the window offers to restore a session if penpath stopped
without closing.

## The window

- **History** (left): the session as a tree of steps. The photo is the root,
  and each change you apply adds a step below the one you're on. Each step has
  a status: `queued`, `running` (with its stage), `ready`, `failed` or
  `stale`. Hover a step for a thumbnail and the list of what it changed.
  Click a step to show it. The breadcrumb above the tree links back to every
  step on its path.
- **Canvas** (middle): the active step's picture or drawing. Zoom with the
  wheel (at the cursor) and drag to pan. *View > Show travel* draws pen-up moves
  as thin grey lines. *View > Layers* shows or hides each pen.
- **Inspector** (right): the active step's settings in five tabs: Image,
  Style, Pens, Page and Text. These are the same settings as the command line,
  so nothing is left out.
- **Options** (bottom): the variants you are still choosing between, and the
  steps you pinned.
- **Status bar**: zoom on the left. On the right: ink length, pen lifts and
  pens of the drawing shown, plus the plot time on the last machine you
  exported to.

Drawings are made in the background. A step first gets a quick draft, then
the full drawing, and the window stays usable while they run. The **Jobs**
button lists what is running and queued (with Cancel) and any failed steps
(with Retry and Details).

*View > Theme* switches between Light, Dark and System (follows the desktop).
The choice is remembered.

![The same window in the dark theme](images/gui/main_window_dark.png)

*View > Language* chooses English or Spanish; *Same as the computer*, the
default, follows your system. The change shows the next time you start penpath.
Menus, dialogs, setting names, their explanations (the **?**) and messages are
translated. Styles, filters and the values you type, such as `flow_hatch` or
`auto`, keep their names in every language, as do the command line and project
files. The names penpath gives to steps, such as `crop` or `spacing=0.8`, and
the details of some errors are in English.

## A first drawing, step by step

### 1. Open a photo

*File > Open photo...* (Ctrl+O) or `penpath gui photo.jpg`. The root step uses
`penpath convert`'s defaults. The session isn't saved in a folder you chose
yet: the title starts with `*` and everything is autosaved to a recovery folder
(see [Sessions](#sessions-and-saving)). Use *File > Save as...* to give it a
name.

### 2. Prepare the picture (optional)

Inspector > Image:

- **Filters**: the same filter chain as `convert -f` (contrast, levels,
  denoise, soft background, ...). Add filters, reorder them, turn them on or
  off, and type the arguments as `key=value, ...`.
- **Image steps** make a new picture, stored in the session:
  - *Crop / rotate...*: turn by 90° or any angle, then drag the frame or type
    its size. *Aspect* locks the frame to 1:1, 4:3, 3:2, 16:9, A paper or the
    photo's own shape. This step is GUI-only.
  - *Cut out...*: with no marks, a model finds the subject (people or any
    subject). Keep points, leave-out points and a box send it to MobileSAM
    instead (like `penpath cutout --point/--exclude/--box`).
  - *Erase...*: paint over an object, or drag rectangles round it, and LaMa
    fills the area in (like `penpath erase`).
  - *Upscale 4x* and *Denoise* for small or grainy photos.

  The Cut out and Erase editors show the picture as it is, the mask, or the
  result. *Preview* computes it in the background, and *Apply* makes one step.

### 3. Pick a style

**Not sure where to start?** *View > Suggest styles...* (Ctrl+Shift+G, or
**Suggest styles** in the toolbar) looks at the photo and shows five ways to draw
it, best first, each with a quick preview and the reason it suits the photo. It
is [`penpath suggest`](CLI.md#penpath-suggest--five-ways-to-draw-a-photo) in the
window. The previews take about a minute and are drawn on smaller paper, so
their lines look coarser than the real drawing.

- **Use** adds that drawing as a step. The window stays on the step you opened it
  on, so using another one makes a second branch.
- Tick several and press **Try in parallel** to compare them (see step 6).

A suggestion sets the style and all the image settings it needs: removing the
background, noise, dark or flat tones. Filters you had set are replaced; your page,
pens, texts and frame stay. To find the subject it needs the two cut-out models, and
offers to download them the first time (about 355 MB). If you say no, the
suggestions are more general.

![Five suggestions for the owl photo](images/gui/suggestions.png)

*View > Style gallery* (Ctrl+G) draws every style and preset on your picture
as quick drafts, starting with the cards in view. Search by name or
description, or filter by family (lines and outlines, hatching, dots and
meshes, one line). Click a card to see it larger with its description.

- **Use** (or double-click) adds a drawing step in that style.
- **Use & edit** opens it in the Inspector as a draft to adjust before you
  apply it.
- Tick several cards and press **Try in parallel** for one branch per style
  (see step 6).

![The style gallery on the owl photo, with flow_hatch selected](images/gui/style_gallery.png)

### 4. Adjust the settings

Change anything in the Inspector: style settings, pens (one pen or a palette),
page size and margin, texts. A changed field turns blue and gets a reset
button, and its tab gets a dot. Rarely used settings are folded under
*Advanced*. The search box shows only the matching settings in every tab.

**Not sure what a setting does?** Click the **?** beside it, or press F1 in its
field. An explanation opens below: what the setting changes, when to raise or
lower it, and what it costs. It stays open while you try values; click the **?**
again to close it. Eleven settings that are hard to describe also show the same
drawing with a low and a high value. Hovering shows the short version. The last line is the
setting's name in project files, which the search box also finds. Under the
filter list on the *Image* tab, the **?** explains the selected filter and the
values you can type; hover a name in its *Add* menu for a short version. *Help > Words
used here* explains the app's own words, such as style, draft, seed and
variation.

![The explanation of a setting, opened below it](images/gui/help.png)

**Texts** can be placed by hand. While the *Text* tab is open, every text
shows on the drawing in a dashed box:

- Drag the text to move it. The arrow keys move the selected one by 1 mm, or
  10 mm with Shift.
- Drag the square handle to change the size.
- Drag the round handle to turn it. Hold Shift to stop every 15°.

![A text in a script font being placed on the owl drawing](images/gui/text.png)

This only changes the text's position, size and rotation settings, so
`penpath convert --project` draws the same.

A **frame** finishes the drawing like a card or a framed print. Choose one
under *Page > Frame*; each style shows a small picture of itself. The number of
lines, their gap, the corner size and the pen are below it, and the rest is
under *Advanced*. The *Vary...* button beside the list draws several frames at
once. The styles are described in [CLI.md](CLI.md#frames).

![A notched frame of three lines chosen on the Page tab](images/gui/frame.png)

Edits are a **draft**. After a short pause a low-resolution preview is drawn.
**Apply** (Ctrl+Return) records all the changes as one new step, and
**Discard** drops them. If you leave the step with a draft open, the window
asks: Apply, Discard or Stay. A value that isn't valid shows why (for example
*max_spacing must be at least spacing*), and Apply waits until it is fixed.

### 5. Draw parts of the photo their own way (optional)

*Style > Choose parts...* splits the photo into parts, such as the sky, a tree or
a wall, so that each can have its own style or stay blank paper.

![The olive tree photo split into parts: the sky is left blank and the tree is drawn in flow_hatch with a green pen](images/gui/parts.png)

1. penpath suggests the parts. *Objects* finds what belongs together with a small
   model (45 MB, `ml` extra) in 10 to 30 seconds. *Areas of one colour* is quicker
   and needs no model; it works well on buildings, and poorly on faces and fur.
   Choose one and press **Suggest parts** to look again.
2. Click parts on the photo, or in the list, to select them. A second click on the
   photo leaves one out again. **Merge** joins the selected ones, **Split** takes
   them apart. Double-click a name in the list to change it.
   **Group alike** does a first round for you: it joins parts of like colour and
   texture. It does not know what they show, so check it.
3. **Suggest styles** leaves calm backgrounds, such as the sky, as paper and picks a
   style for each texture. Or choose how the selected parts are drawn: the main
   style, blank paper, or any style or preset. *Lines* below 100 % draws fewer lines (hatch, patch hatch and flow
   hatch). *Pen* gives them their own pen: pick one, then change its colour, name or
   width below. Parts with the same pen are drawn together, so the plotter stops once
   for each pen.
4. **Apply** makes one step. *Choose parts...* on that step opens the same parts
   again, to change them.

**Make a part yourself, or put a suggested one right**, with the buttons under the
list:

- *Brush* and *Rectangle* mark an area by hand.
- *Object* and *Box* find an outline for you: click a thing, or drag a box round it
  (same model as the suggestions, a few seconds).
- What you mark becomes a **New part**, joins the selected part (**Add**), or leaves it
  for the part next to it (**Take away**). After a new part the choice moves to *Add*,
  so the next stroke goes on with it; press *New part* to start another.

*Suggest parts* keeps the parts you made or corrected in this window, and splits the
rest of the photo again.

Ctrl+Z and Ctrl+Shift+Z undo and redo inside the window. Parts work with a single
pen, not with a palette. A crop made afterwards crops the parts too.

### 6. Try several versions at once

Press the **Vary...** button next to any setting (or the style type), or
choose **Try variations...** on a step's right-click menu. Each row is one
setting:

- **Values**: a comma-separated list.
- **Range**: from, to, and how many values.
- **Choices**: tick boxes for switches, drop-downs and the style.

Several rows give every combination. The dialog says how many variants that
makes, how many are already drawn (from the session's cache), and roughly how
long the others will take. **Make variants** adds them as one *group* under
the step and draws them in the background. The step you're on doesn't change.
More than 12 variants asks first.

![Varying the spacing of flow_hatch: three values from 0.4 to 1.2 mm](images/gui/variations.png)

The group appears in the Options dock and in the history with its own colour.

### 7. Compare and choose

*View > Compare* (Ctrl+K), or **Compare group...** on a variant's menu, puts
the variants side by side. Zoom and scroll are shared by every tile. Once a
full drawing is made, its tile shows the ink length, plot time, lifts and
strokes. **Score likeness** works out how much each drawing looks like the
photo (slow, runs in the background). You can sort by any of these numbers.

![Three spacings of flow_hatch compared, zoomed on the owl's head](images/gui/compare.png)

- **Pin** the ones worth keeping. A pinned step gets a star and is never
  cleaned away.
- **Compare two**: a divider to drag across a pair, or *Flicker* between them.
- **Export selected...** writes several at once, with a name pattern.
  **Contact sheet...** saves a PNG of the tiles.
- **Resolve group...** keeps the group's pinned steps and deletes the rest,
  after asking.

### 8. Export and plot

*File > Export...* (Ctrl+E), or **Export** on a step's menu or a compare
tile, writes:

- the **SVG**,
- **G-code** for a machine profile you choose in the dialog (built-in
  profiles such as `aquila`, `marlin_pen`, `servo`, or
  [your own machine](#set-up-your-machine)),
- the **project YAML**, with the `penpath convert --project ...` command
  that reproduces the drawing (Copy button).

![The export dialog: SVG, G-code for a machine profile, project file, and the plot numbers](images/gui/export.png)

The dialog shows the plot numbers for that machine, and warns when the
drawing had to be moved or shrunk to fit the bed. Files go into the session's
`exports/` folder by default, named after the step. Existing files are only
replaced after asking.

**Save to SD card...** writes the G-code for the chosen machine straight to a
memory card (or USB stick) in the computer. It suggests a short name the
printer's screen shows whole, such as `OWL`, with a number if that name is
taken. The file is read back to check it, other files on the card are left
alone, and one of the same name is only replaced after asking. Eject the card
before you take it out.

#### Set up your machine

*File > Set up a machine...*, or **New machine...** in the export dialog, asks a
few questions about your 3D printer with a pen holder, pen plotter or V-plotter,
and says how to find each answer. The picture follows what you type: the bed or
drawing area, the part the pen can reach, and where the pen is.

![Setting up a machine: questions about the pen, and a picture of the bed with the area the pen can reach](images/gui/machine.png)

**Paste a report...** on the first page fills in what the machine says about
itself: its answer to `M115` (Marlin, Klipper) or `$$` (GRBL, FluidNC). It lists
what it found and what it left out.

Leave a field empty when you don't know the answer: penpath uses the value shown
in grey, and the last page lists those values with what to do before the first
plot. The machine is saved in a file of its own and chosen for export; it also
works on the command line with `--profile`. **Change...** beside it asks again
with your answers filled in.

The drawing that tests a machine and measures the pen's offset is made on the
command line for now: see [Test the machine](MACHINES.md#test-the-machine).

The GUI doesn't talk to the plotter over the network or USB
([#330](https://github.com/sermelo/penpath/issues/330)).

## Going back and branching

Nothing is ever overwritten. Every applied change is a new step, so going
back is just choosing an older step:

- **Undo** (Ctrl+Z) goes to the parent step. **Redo** (Ctrl+Shift+Z) goes back
  down.
- Click any step in the history to show it. A change applied there starts a
  new **branch** next to the old one.
- Right-click a step for more:
  - *Rename* and *Note*.
  - *Pin / Unpin*.
  - *Cancel job* or *Retry*.
  - *Edit as new branch*: change a step in the middle. The steps below it are
    replayed onto the new branch, and the old branch stays for comparison.
  - *Disable step*: replays the later steps without it.
  - *Try variations...*, *Compare group...* and *Export...*.
  - *Delete branch*: asks first and shows how many steps go. Pinned steps and
    open groups need a second confirmation.

Image steps whose input picture changed in a replay are marked `stale`. They
run again by themselves when you show or export them.

## Sessions and saving

A session is a folder, `NAME.penpath`:

| Inside | What it holds |
|---|---|
| `session.json` | The tree: every step with its full settings, labels, notes, pins and groups |
| `source/` | A copy of the photo |
| `assets/` | Pictures made by image steps (crop, cut-out, erase, upscale, denoise), named by content |
| `cache/` | Computed drafts, drawings and previews, kept under 2 GB (see below). Anything removed is rebuilt when needed |
| `exports/` | The default folder for exported files |
| `open.lock` | Present while a penpath window has the session open |

- **Autosave**: every new step, rename, note or pin is written at once, and
  job statuses every two minutes. There is no "unsaved changes" state for a
  session with a folder.
- **Unsaved sessions** (a photo opened, no *Save as* yet) are saved into a
  recovery folder (see below). Closing one that has steps asks Save as / Don't
  save / Cancel.
- **Crash recovery**: if penpath stops without closing, the next `penpath gui`
  offers to restore the session (Restore / Discard / Later) and queues its
  unfinished jobs again.
- **One window per session**: a session open in another running penpath is
  refused, and *Open anyway* is offered.
- **After an upgrade**: old drawings are still shown, marked "made with
  penpath X", and redrawn when you look at them. Steps whose settings the new
  version no longer accepts are listed with the failing keys, with *Edit...*
  (fix them in a copy) and *Revert*. Nothing is changed silently.
- **Disk space**: every save (and the autosave, so also deleting a branch or
  resolving a group) and closing the window bring the `cache/` folder down to
  2 GB, removing the results used longest ago first. The results of the
  active step, pinned steps, open variant groups and running jobs always stay,
  so the folder can be bigger while those alone need more. **File > Clear
  cache...** says how much can be freed and frees it all. A removed result is
  redrawn when you look at that step again. `penpath session clean` does the
  same from the terminal.

The same folders work from the terminal, so you can script variants and
open them in the window, or the other way round:

```bash
penpath session new owl.jpg                                   # -> owl.penpath
penpath session add owl.penpath draw --set pfm=flow_hatch
penpath session vary owl.penpath draw --set pfm.settings.spacing=0.6,0.8,1.2 --name spacing
penpath gui owl.penpath
```

See [`penpath session`](CLI.md#penpath-session--gui-sessions-from-the-terminal).

## Keyboard shortcuts

On macOS, Ctrl is ⌘ (Command).

| Keys | Does |
|---|---|
| Ctrl+O | Open photo |
| Ctrl+Shift+O | Open session |
| Ctrl+D | Open drawing |
| Ctrl+S | Save |
| Ctrl+Shift+S | Save as |
| Ctrl+E | Export |
| Ctrl+Q | Quit |
| Ctrl+Z | Undo: go to the parent step (in the Cut out and Erase editors: undo the last mark) |
| Ctrl+Shift+Z | Redo |
| Ctrl+Return | Apply the Inspector's draft |
| Ctrl++ / Ctrl+- | Zoom in / out (also the mouse wheel) |
| Ctrl+0 | Fit the picture in the window |
| Ctrl+1 | Actual size (100 %) |
| Ctrl+G | Style gallery |
| Ctrl+Shift+G | Suggest styles |
| Ctrl+K | Compare |
| F1 | Explain the setting you are in (again: close) |

Save as, Quit, Zoom in and Zoom out use each OS's standard keys. The table
shows the Linux and macOS ones; on Windows, Save as and Quit have none (use the
File menu or close the window).

## Where the GUI keeps its files

Your sessions go wherever you save them. Besides those:

| | Linux | macOS | Windows |
|---|---|---|---|
| Unsaved and recovered sessions | `~/.local/share/penpath/recovery` | `~/Library/Application Support/penpath/recovery` | `%LOCALAPPDATA%\penpath\recovery` |
| Window settings (theme, language, last machine profile) | `~/.config/penpath/penpath.conf` | `~/Library/Preferences/com.penpath.penpath.plist` | Registry: `HKEY_CURRENT_USER\Software\penpath\penpath` |
| Models (shared with the CLI) | `~/.cache/penpath` | `~/Library/Caches/penpath` | `%LOCALAPPDATA%\penpath\Cache` |
| Config and machine profiles (shared with the CLI) | `~/.config/penpath` | `~/Library/Application Support/penpath` | `%LOCALAPPDATA%\penpath` |

`PENPATH_RECOVERY_DIR` moves the recovery folder (on Linux it also follows
`XDG_DATA_HOME`). The config and cache folders follow the variables listed
in the [README](../README.md#installation).

## Not in this version

- **No editing strokes by hand.** Texts and frames are settings, so they
  survive replays.
- **No sending to the plotter over the network or USB** ([#330](https://github.com/sermelo/penpath/issues/330)).
- **macOS menu bar says "Python"** when penpath is installed with pip: macOS
  takes the application menu's name from the app bundle, which is the Python
  program here. The Dock and the windows show penpath's icon. The
  [downloaded app](#download-the-app) says penpath.
- **The downloadable apps are not signed**, so Windows and macOS warn before
  the first start ([how to open them](#download-the-app)).

## Screenshots

The pictures on this page come from `scripts/gui_screenshots.py`. It runs the
GUI offscreen on the public-domain [owl photo](images/sources/README.md),
with its own temporary settings. To update them:

```bash
QT_QPA_PLATFORM=offscreen python scripts/gui_screenshots.py
```

The before/after pictures inside the app's help come from
`scripts/help_pictures.py`, with the values given in
`src/penpath/gui/help_text.yaml`.
