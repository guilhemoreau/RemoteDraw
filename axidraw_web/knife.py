"""Drag-knife cut path from an axicli digest. Pure Python, all geometry in mm.

Pipeline: parse_digest -> classify -> order -> orient -> start_at_corner -> tip_path -> pivot_path.
The tip is the point of the blade (must follow the drawn line); the pivot is the holder axis the
AxiDraw actually moves, `blade_offset` mm ahead of the tip along the direction of travel.
"""
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .parse import _length_mm

EPS = 1e-9
CORNER_DEG = 30.0
SWIVEL_STEP = math.radians(10)


@dataclass
class Item:
    points: list
    kind: str  # "shape" | "hole" | "line"
    depth: int
    closed: bool


# ---- input / output ------------------------------------------------------
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_digest(data: bytes):
    """Return (width_mm, height_mm, [polyline as [(x, y) mm]]) from an axicli digest / our cut SVG."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        raise ValueError("The cut path could not be read.")
    if _local(root.tag) != "svg":
        raise ValueError("The cut path could not be read.")
    w, h = _length_mm(root.get("width")), _length_mm(root.get("height"))
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    if not (w and h):
        raise ValueError("The cut path has no size.")
    sx = sy = 1.0
    if len(vb) == 4 and float(vb[2]) > 0 and float(vb[3]) > 0:
        sx, sy = w / float(vb[2]), h / float(vb[3])
    polys = []
    for el in root.iter():
        if _local(el.tag) != "polyline":
            continue
        nums = (el.get("points") or "").replace(",", " ").split()
        pts = [(float(nums[i]) * sx, float(nums[i + 1]) * sy) for i in range(0, len(nums) - 1, 2)]
        if len(pts) >= 2:
            polys.append(pts)
    return w, h, polys


def _points(pts):
    return " ".join(f"{x:.4f},{y:.4f}" for x, y in pts)


def preview_svg(width_mm, height_mm, tips, pivots) -> bytes:
    """Two layers for the UI: class "line" = where the blade tip cuts, class "knife" = holder (pivot) path."""
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width_mm:.3f} {height_mm:.3f}">',
           '<g class="line">']
    out += [f'<polyline points="{_points(p)}"/>' for p in tips]
    out += ['</g>', '<g class="knife">']
    out += [f'<polyline points="{_points(p)}"/>' for p in pivots]
    out += ['</g>', '</svg>', '']
    return "\n".join(out).encode()


def write_svg(width_mm, height_mm, polylines) -> bytes:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm:.3f}mm" height="{height_mm:.3f}mm" '
        f'viewBox="0 0 {width_mm:.3f} {height_mm:.3f}">',
        '<g fill="none" stroke="#000" stroke-width="0.2" stroke-linejoin="round">',
    ]
    for pts in polylines:
        lines.append(f'<polyline points="{_points(pts)}"/>')
    lines += ["</g>", "</svg>", ""]
    return "\n".join(lines).encode()


# ---- geometry helpers ----------------------------------------------------
def is_closed(pts, tol=1e-3):
    return len(pts) >= 4 and math.dist(pts[0], pts[-1]) <= tol


def signed_area(pts):
    """Shoelace sum; positive = clockwise on a y-down screen."""
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1])) / 2


def _inside(p, poly):
    x, y = p
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    return (dx / d, dy / d) if d > EPS else (0.0, 0.0)


def _turn(a, b):
    """Signed angle from direction a to direction b, radians."""
    return math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1])


def _dedupe(pts):
    out = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, out[-1]) > EPS:
            out.append(p)
    return out


# ---- pipeline ------------------------------------------------------------
GRID = 10.0  # mm; cell size of the spatial indexes below


def _cell(x, y):
    return (int(x // GRID), int(y // GRID))


def classify(polys, cut_type):
    """Nesting depth of each polyline = how many closed outlines contain its first point.
    Closed outlines are indexed by the grid cells their bounding box covers."""
    index, boxes = {}, {}
    for i, p in enumerate(polys):
        if not is_closed(p):
            continue
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        box = (min(xs), min(ys), max(xs), max(ys))
        boxes[i] = box
        (cx0, cy0), (cx1, cy1) = _cell(box[0], box[1]), _cell(box[2], box[3])
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                index.setdefault((cx, cy), []).append(i)
    items = []
    for i, pts in enumerate(polys):
        c = i in boxes
        x, y = pts[0]
        depth = 0
        for j in index.get(_cell(x, y), ()):
            b = boxes[j]
            if j != i and b[0] <= x <= b[2] and b[1] <= y <= b[3] and _inside((x, y), polys[j][:-1]):
                depth += 1
        if not c:
            kind = "line"
        elif cut_type == "shapes":
            kind = "shape"
        elif cut_type == "holes":
            kind = "hole"
        else:
            kind = "shape" if depth % 2 == 0 else "hole"
        items.append(Item(list(pts), kind, depth, c))
    return items


def _nearest(grid, pos):
    """Pop the item in `grid` (cell -> list of items) whose start is nearest to pos; rings of cells outward."""
    cx, cy = _cell(*pos)
    best, best_d, r = None, math.inf, 0
    while True:
        for dx in range(-r, r + 1):
            for dy in (range(-r, r + 1) if abs(dx) == r else (-r, r)):
                for it in grid.get((cx + dx, cy + dy), ()):
                    d = math.dist(pos, it.points[0])
                    if d < best_d:
                        best, best_d = it, d
        # cells beyond ring r are at least r*GRID away
        if best is not None and best_d <= r * GRID:
            break
        r += 1
        if r > 100000:
            break
    cell = grid[_cell(*best.points[0])]
    cell.remove(best)
    if not cell:
        del grid[_cell(*best.points[0])]
    return best


def order(items):
    """Deepest first (inner cuts before the outline around them); nearest neighbour within a depth."""
    out, pos = [], (0.0, 0.0)
    for depth in sorted({i.depth for i in items}, reverse=True):
        grid = {}
        for it in items:
            if it.depth == depth:
                grid.setdefault(_cell(*it.points[0]), []).append(it)
        while grid:
            nxt = _nearest(grid, pos)
            out.append(nxt)
            pos = nxt.points[-1]
    return out


def orient(pts, kind):
    """Shapes clockwise, holes counter-clockwise (screen, y-down)."""
    area = signed_area(pts[:-1])
    if (kind == "shape" and area < 0) or (kind == "hole" and area > 0):
        return pts[::-1]
    return pts


def start_at_corner(pts, threshold_deg=CORNER_DEG):
    """Closed ring: drop collinear points, then start at the sharpest corner if it is >= threshold."""
    ring = _dedupe(pts[:-1])
    if len(ring) < 3:
        return pts
    kept = []
    n = len(ring)
    for i in range(n):
        a = _unit(ring[i - 1], ring[i])
        b = _unit(ring[i], ring[(i + 1) % n])
        if abs(_turn(a, b)) > math.radians(0.5):
            kept.append(ring[i])
    ring = kept if len(kept) >= 3 else ring
    n = len(ring)
    angles = [abs(_turn(_unit(ring[i - 1], ring[i]), _unit(ring[i], ring[(i + 1) % n]))) for i in range(n)]
    best = max(range(n), key=lambda i: angles[i])
    if math.degrees(angles[best]) >= threshold_deg:
        ring = ring[best:] + ring[:best]
    return ring + [ring[0]]


def tip_path(pts, passes, overlap):
    """Closed: loop `passes` times without lifting, then re-cut the first `overlap` mm. Open: unchanged."""
    if not is_closed(pts):
        return list(pts)
    ring = _dedupe(pts)
    perimeter = sum(math.dist(a, b) for a, b in zip(ring, ring[1:]))
    out = list(ring)
    for _ in range(passes - 1):
        out += ring[1:]
    remaining = min(overlap, perimeter)
    for a, b in zip(ring, ring[1:]):
        if remaining <= EPS:
            break
        seg = math.dist(a, b)
        if seg <= remaining:
            out.append(b)
            remaining -= seg
        else:
            t = remaining / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            remaining = 0
    return out


def pivot_path(tip, offset):
    """Pivot runs `offset` ahead of the tip; at each vertex it swivels around the vertex (tip turns in place)."""
    tip = _dedupe(tip)
    if offset <= 0 or len(tip) < 2:
        return list(tip)
    dirs = [_unit(a, b) for a, b in zip(tip, tip[1:])]
    out = [(tip[0][0] + dirs[0][0] * offset, tip[0][1] + dirs[0][1] * offset)]
    for i in range(1, len(tip) - 1):
        v, a, b = tip[i], dirs[i - 1], dirs[i]
        out.append((v[0] + a[0] * offset, v[1] + a[1] * offset))
        theta = _turn(a, b)
        if abs(theta) > 1e-6:
            steps = max(1, math.ceil(abs(theta) / SWIVEL_STEP))
            start = math.atan2(a[1], a[0])
            for k in range(1, steps + 1):
                phi = start + theta * k / steps
                out.append((v[0] + offset * math.cos(phi), v[1] + offset * math.sin(phi)))
    end, d = tip[-1], dirs[-1]
    out.append((end[0] + d[0] * offset, end[1] + d[1] * offset))
    return out


def build(digest: bytes, s: dict):
    """Digest SVG + cut settings -> (cut SVG bytes in mm, stats {shapes, holes, lines}, preview SVG bytes)."""
    width, height, polys = parse_digest(digest)
    items = order(classify(polys, s["cut_type"]))
    if not items:
        raise ValueError("Nothing to cut in this file.")
    out, tips = [], []
    for it in items:
        if it.closed:
            ring = start_at_corner(orient(it.points, it.kind))
            tip = tip_path(ring, 1, s["cut_overlap"])
            out.append(pivot_path(tip_path(ring, s["cut_passes"], s["cut_overlap"]), s["blade_offset"]))
        else:
            tip = list(it.points)
            path = pivot_path(it.points, s["blade_offset"])
            out += [path] * s["cut_passes"]  # lift between passes: a drag knife can't reverse
        tips.append(tip)
    stats = {name: sum(1 for i in items if i.kind == kind)
             for name, kind in (("shapes", "shape"), ("holes", "hole"), ("lines", "line"))}
    return write_svg(width, height, out), stats, preview_svg(width, height, tips, out)
