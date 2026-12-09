# Cutter mode — Design

Date: 2026-12-09 · Status: decided by Claude on the owner's "do your thing"

## Intent

The AxiDraw gets two modes: **Plot** (pen) and **Cut** (drag knife). Material: paper and card.
The owner must be able to cut **holes** and **shapes**, and choose which.
Menu: **Plot · Cut · Advanced**.

Starting point: the owner's `drag_knife.py`. Kept: blade offset compensation, multi-pass,
circle-aware entry. Replaced because they were broken for this use:
- circles cut twice (svgpathtools already converts them), mixed units, ignored transforms → use `axicli --digest 2`,
  which flattens every shape with transforms and units applied;
- corner overcut reverses the blade 180° (a drag knife can't) → swivel arc around the corner instead;
- no closing overlap; external lead-in scars holes → closing overlap re-cuts the start, no lead-in needed;
- numpy/scipy/svgpathtools on a Pi 1 → stdlib only.

## Goals / non-goals

- Goals: correct-size cuts from any SVG the pen mode accepts; holes vs shapes choice; cut order that keeps parts
  from shifting; preview of the actual knife path; pause/resume/cancel identical to Plot.
- Non-goals: kerf compensation, tangential knife, registration marks, vinyl weeding lines, per-shape choice.
- Anti-goals: blade reversals; any cut mark outside the drawn line; heavy dependencies.

## Approaches

1. Port the script with numpy/svgpathtools. Fixes needed anyway; slow imports on Pi 1. Rejected.
2. Own SVG parser in pure Python. Re-implements what axicli already does well. Rejected.
3. **axicli digest → pure-Python knife geometry → plain mm SVG → axicli plots it with path order kept. Picked.**

## How it works

```
current.svg ─ axicli --digest 2 ─> digest.svg (polylines, inches, transforms applied)
            └ knife.build(digest, settings) ─> cut.svg (mm polylines, knife path) + stats
cut.svg ─ axicli --reordering 4 (keep order), cut speed & knife depth ─> AxiDraw
```

Knife geometry (`axidraw_web/knife.py`, pure, mm):
1. **Classify** closed polylines by nesting depth (point-in-polygon).
   Cut type: *Auto* — outermost = shape, inside it = hole, inside that = shape… (letters like "O" work);
   *Shapes* — every closed path is a shape; *Holes* — every closed path is a hole. Open paths are cut as lines.
2. **Order**: deepest first (holes before the shape around them), nearest-neighbour within a depth.
3. **Direction**: shapes clockwise, holes counter-clockwise (part on the blade's right, same edge quality on parts).
4. **Start** at the sharpest corner (≥ 30°) so the seam hides in a corner; else the first point.
5. **Passes** loop continuously (no lift), then **overlap** re-cuts the first N mm so the start, cut before the
   blade had aligned, is clean.
6. **Blade offset**: the pivot runs `offset` ahead of the tip along the direction of travel; at each vertex the pivot
   swivels on an arc of radius `offset` around the vertex (≤ 10° steps) so the tip turns in place on the line.

## Settings

| key | where | range | default |
|---|---|---|---|
| cut_type | Cut | auto / shapes / holes | auto |
| cut_passes | Cut | 1–10 | 1 |
| cut_speed | Cut (speed pen down) | 1–100 | 15 |
| cut_depth | Cut (pen down height, Test button) | 0–100 | 20 |
| blade_offset | Advanced › Cutting (mm) | 0–2 | 0.25 |
| cut_overlap | Advanced › Cutting (mm) | 0–20 | 2 |

Model moves from Plot to Advanced › Machine (set once, shared by both modes).
Travel speed, acceleration, pen up height, servo stay shared.
Cut runs always use 1 copy and keep path order.

## Server

- Job has a `mode` (`plot` | `cut`). Pause/Resume/Cancel act on the job whatever its mode.
- After upload, background chain (pre-emptible, like the estimate): plot estimate → digest → build cut path →
  cut estimate. Cut-setting changes rebuild the cut path from the cached digest and re-estimate.
- State adds: `mode`, `background` (pre-emptible work running), `cut_ready`, `cut_estimate_s`,
  `cut_stats` `{shapes, holes, lines}`, `cut_message`.
- API adds: `POST /api/cut`, `GET /api/file?kind=cut`.

## Interface

Cut tab = same file block as Plot, but the preview shows the knife path and the info reads
`3 shapes · 2 holes`, `About 4 min`. Primary button **Cut**. Below: Cut type, Passes, Cutting speed,
Knife depth + Test. Status word says *Cutting* during a cut job.

## Calls made by Claude

- Corner overcut dropped (swivel reaches the corner; overcut would scar a part or a hole). Closing overlap kept.
- Shapes clockwise / holes counter-clockwise.
- Default knife depth 20 and cut speed 15 are starting points to tune on scrap card.
- The digest's curve resolution is axicli's own; fine for paper/card.
