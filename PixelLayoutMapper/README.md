# PixelLayoutMapper

A small local web app for mapping every LED pixel of a build to a real 2D
position, then exporting it as JSON. The NanoPixel firmware can use that file
directly as its `layout.json`.

## Run

```powershell
python server.py
```

This opens <http://127.0.0.1:8077>. It needs Python 3.8+ only, with nothing to
install. Options: `--port 9000`, `--no-browser`, and
`--firmware-dir <folder>` (defaults to the NanoPixel project folder this one is in).

This is a PC tool. It lives in the NanoPixel repo for convenience, but is never
copied to the Pico: MicroPico skips it (`.vscode/settings.json`) and so does the
GitHub updater (`wanted()` in `updater.py`).

Everything autosaves to `data/`:

| File | What |
|------|------|
| `data/library.json` | your components |
| `data/maps/<name>.json` | each map |
| `data/exports/<name>.json` | exports you saved |

## Components tab: build reusable shapes

- Create a **triangle, square, hexagon, N-sided polygon, line, circle/ring,
  grid/matrix**, or a **custom** shape where you click to place each dot.
- Shape settings: side length, LEDs per side, an LED on each corner or not,
  inset from the edge (for a strip sitting inside a printed channel), data
  direction, and which corner the data enters.
- The dots are in **data order**. Green = first LED (data in), red = last.
  You can drag dots, add dots (**A**), delete them, reverse the order, or shift
  which dot comes first. Snap size is adjustable.
- A component is a template. Editing it updates every copy on every map.

## Map tab: place the pieces

- Click **Place** on a component, then drag it. Each placed piece moves,
  rotates and exports as one **group**.
- **Snap to grid** and **snap corners to other pieces**, so triangles
  tessellate exactly. Hold **Alt** while dragging to move freely.
- **R** / **Shift+R** rotate by the step (default 15°; the buttons do ±15° and
  ±60°). **F** mirrors. Arrow keys nudge, Ctrl+D duplicates, Del deletes,
  Ctrl+Z / Ctrl+Y undo and redo. Shift+click selects several pieces, which
  then rotate around their shared centre.
- **Data outputs & chain order** (left panel): one box per Pico GPIO pin, with
  a current limit. The list order is the order the data wire visits the
  pieces. Reorder with ↑ ↓. Dashed arrows on the map show the chain.
- **Group / cluster tag**: give pieces a tag such as `ring`, `outer` or
  `spokes`. Tags are exported as `groups`, so patterns can target clusters.
- **Units** (top bar) switches every input between mm, cm, m and in.
  Internally everything is stored in mm.

## Export

**Export JSON** offers these coordinate options:

- **mm / cm / m / in**: real-world positions.
- **Integer grid (lowest common denominator)**: positions are rounded to the
  resolution, then divided by the largest step that fits all of them, giving
  the smallest whole-number grid. Freely rotated pieces usually come out at
  1 unit = the resolution; regular grids collapse to their LED spacing.
- **Normalised 0–1**: the longest side runs from 0 to 1.

You also choose the origin (top-left with y down, or bottom-left with y up,
or the centre), the decimal places, an optional flat `pixels` list, and the
outlines.

Then **Download**, **Save to data/exports**, or **Send to NanoPixel
layout.json**. The last one writes straight into the firmware folder and keeps
the old file as `layout.backup.json`. Upload it to the Pico with MicroPico.

### Format (`pixelmap-v1`)

```jsonc
{
  "format": "pixelmap-v1", "units": "cm", "unit_mm": 10,
  "origin": "top-left", "y_axis": "down", "width": 31.67, "height": 19.66,
  "count": 100,
  "outputs": [ {"pin": 0, "max_ma": 8000, "start": 0, "count": 81, "chain": ["T1", "T2", "T3"]} ],
  "groups":  { "ring": ["T1", "T3"], "type:triangle": ["T1", "T2", "T3"] },
  "pieces": {
    "T1": { "type": "triangle", "component": "Triangle 27 (9/side)", "group": "ring",
            "output": 0, "start": 0, "leds": 27, "closed": true,
            "pixels": [[8.75, 0.72], ...],   // one [x, y] per LED, in data order
            "path":   [[8.66, 0], ...] }     // outline
  },
  "pixels": [[x, y], ...]                    // optional: every LED, index = LED number
}
```

LED number = the output's `start` plus the position in the chain. Outputs
are numbered in order.
