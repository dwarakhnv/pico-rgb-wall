# How to send me the layout and wiring

The patterns are all computed from **where every pixel physically sits** and
**the order the data reaches it**. If I have both of those, any pattern
(sweeps, rings, spins, chases that jump from shape to shape, sound-reactive,
and so on) maps correctly onto the real piece. Here's the quickest way to get
me that information.

## Step 1: Label every piece

Put a piece of tape on each part: `T1`…`T16` for triangles and `L1`…`L8` for
lines. Number them however you like. The names just need to match across the
drawing and the wiring list.

## Step 2: Send the shape (pick ONE option)

**A. Best: a drawing to scale, exported as SVG.** Use any drawing app:
Figma, Inkscape, Illustrator, PowerPoint, Keynote or Google Slides
(*File → Download → SVG*).
- One shape per piece (a triangle polygon, or a line), drawn to real scale.
- Put the piece's name (`T1`) as a text label on or next to it.
- Put a small dot on the corner or end where **DATA IN** enters that piece.

I can read exact coordinates straight out of the SVG.

**B. Easy: a photo of a sketch on graph paper.**
- 1 square = 1 inch (or 1 cm). Say which.
- Draw the pieces as seen **from the front**.
- Label each piece and mark the DATA IN corner with a dot and an arrow
  showing which way the pixels run (clockwise or counter-clockwise).
- Write the corner coordinates if you can (counting squares from the top-left).

**C. A photo of the real thing laid out on the floor or wall** with a tape
measure in the shot, plus labels. This works too, but it's the least precise.

## Step 3: Send the wiring (fill this in)

For each data pin on the Pico, list the pieces in the order the data reaches them:

```
GP0: T1 -> T2 -> T5 -> T6 -> L1 -> L2 ...
GP1: T9 -> ...
```

Then one line per piece:

| Piece | LEDs | Data enters at… | Runs… | Power from | Notes |
|-------|------|-----------------|-------|------------|-------|
| T1 | 27 (9/side) | bottom-left corner | clockwise (from front) | PSU A | |
| T2 | 27 | top corner | counter-clockwise | PSU A | 1 dark LED before first lit one |
| L1 | 19 | top end | downward | PSU B | |

Also tell me:
- **Triangles:** is it exactly 9 LEDs per side? Is there an LED right at each
  corner, or are the corners empty?
- **Lines:** the final LED count of each one (18–20).
- Any **dark or skipped LEDs** (for example, a strip bent round a corner).
- The **power supplies**: volts and amps of each, and which pieces each one
  feeds. I'll set the per-pin current limit to match.
- **Long jumpers** (over about 1 m) between pieces.
- Whether you're using a **level shifter** (3.3 V → 5 V data) or not.

## What I do with it

I turn it into `layout.json`, the only file that describes your build:

```json
"outputs": [ {"pin": 0, "max_ma": 9000, "chain": ["T1", "T2", "L1"]} ],
"pieces": {
  "T1": {"leds": 27, "path": [[0, 26], [15, 0], [30, 26]]},
  "L1": {"leds": 19, "path": [[12, 40], [12, 80]], "skip": 1}
}
```

- `path` = the corners, **in data order**. The first point is DATA IN, and the
  pixels run toward the next point. For a triangle that's 3 corners, and the
  data wraps back to the first. For a line it's start → end.
- Coordinates use any unit, with x to the right and **y down**, seen from the front.
- Optional: `"skip": n` / `"skip_end": n` for dark LEDs at the start or end of
  a piece, and `"counts": [9, 9, 9]` for LEDs per side if it isn't even.

## Step 4: Check it on the real thing

On the control page (**Wiring test**):
- **Tap a piece** in the layout picture. Only that piece lights: **green** =
  first LED (data in), **red** = last LED. If the wrong piece lights, or green
  is at the wrong corner, the chain order or the path is off.
- **Walk pieces** lights each piece in chain order for 1.5 s.
- **Colour by data pin** shows which pieces are on GP0 (red), GP1 (green),
  GP2 (blue).

## Wiring recommendations

- **Use at least 2 data pins**, one per power section (for example, GP0 feeds
  everything on PSU A and GP1 everything on PSU B). Each pin runs on its own
  hardware, so you get double the frame rate, and a dead pixel only breaks
  half the piece. The code supports up to 8 data pins. Just add an output in
  `layout.json`.
- **Data:** add a 330 Ω resistor in series near the Pico on each data pin. A
  74AHCT125 level shifter (3.3 V → 5 V) is strongly recommended at about 600
  pixels and with long runs. Keep the Pico-to-first-pixel wire short, and run
  a ground wire alongside each data wire.
- **Ground:** connect the grounds of both PSUs and the Pico together.
  **Don't** tie the two PSUs' +5 V together. Each feeds its own pieces.
- **Power injection:** each triangle is 27 pixels, which is up to 1.6 A at
  full white. Inject 5 V and GND into every 2–3 triangles (or every piece if
  your wire is thin), and use 18 AWG or heavier for the feeds. Fuse each feed.
- **Budget:** about 16×27 + 8×19 ≈ 584 pixels, up to **~35 A** at full white.
  The firmware limits current per data pin (`max_ma` in `layout.json`), so set
  that to your PSU's rating minus about 15%.
- Put a 1000 µF capacitor across +5 V/GND where each PSU feed enters.
