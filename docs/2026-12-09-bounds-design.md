# Sheet and bounds check — design

Date: 2026-12-09. Status: awaiting approval.

## Intent

Never drive the carriage into the end of its rails, and see at a glance whether a
file fits the sheet and the machine before plotting or cutting. Files keep being
laid out on a sheet-sized artboard beforehand; the Pi does not move artwork.

## Approaches

1. Server composes a positioned copy of the file on a chosen sheet (drag/X-Y/centre).
   Convenient, but replaces auto-rotate and adds a placement layer.
2. **Chosen:** no placement. Sheet outline, machine reach and warnings only. Cheapest,
   keeps files authoritative.

## What the AxiDraw software already does (checked in axidraw.py 3.9.6 on the Pi)

- Every plot is clipped to the document page (`clip_to_page = True`) and to the
  model's travel (V3/A3 = 430 × 297 mm), assuming the carriage started at Home.
- Portrait documents with auto-rotate on are turned 90° counter-clockwise, so they are
  checked against the travel as landscape.

So ink outside the artboard cannot reach the rails. The real risks are:

1. Carriage not at Home when a job starts (Pi just booted, Motors off then moved by
   hand, USB lost). Every coordinate shifts, clipping is wrong, the carriage can hit
   the rail end. Same for the Home command, which walks back by dead reckoning.
2. Wrong model in Advanced → wrong travel limits.
3. Knife holder overrun (blade offset) past the page edge gets clipped, deforming
   corners on the edge.

## Design

**Sheet setting** (in the job column, both Plot and Cut tabs): A3, A4 (default), A5, A6,
Custom (width × height mm). Orientation follows the document: the sheet's long side
matches the document's long side. Saved like other settings.

**Preview** shows the bed as seen from above, home corner top left:
- dotted outline: machine reach for the selected model,
- thin solid outline: the sheet, in the home corner,
- the artwork (plot image or cut path) from the home corner.
Same zoom/pan as today. When the page is auto-rotated, the reach is shown rotated
instead of the artwork, so the file still reads upright.

**Warnings** (one line each under the file info, computed by the server):
- "Larger than the A4 sheet (297 × 420 mm)."
- "Beyond the machine's reach (430 × 297 mm). It will be cut off."
- Cut only: "Knife runs past the page edge. Edge corners will be clipped."
Warnings inform; they do not block, since the AxiDraw clips anyway.

**Home check.** The server tracks whether the carriage position is known.
- Unknown after: server start, Motors off, USB lost or connect failure.
- Known after: a job finishes or is cancelled (both end at Home), or you confirm.
- While unknown: Plot, Cut and Home are disabled, and a line reads
  "Push the carriage to the home corner (top left), then **Done**."
  Done marks it known. Pen up/down and Motors off stay available.
- Resume of a paused job is not gated (axicli resumes from its own saved position).

## Left to the builder

Exact copy, sheet row layout, where the reach dimensions are tabled (from
axidraw_conf.py, in mm), how the preview SVG is composed.
