import math
import unittest
from pathlib import Path

from axidraw_web import knife

FIX = Path(__file__).with_name("fixtures")


def square(x, y, s, ccw=False):
    pts = [(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)]
    return pts[::-1] if ccw else pts


def dist_point_segment(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class TestDigest(unittest.TestCase):
    def test_parse_real_digest(self):
        w, h, polys = knife.parse_digest((FIX / "digest.svg").read_bytes())
        self.assertAlmostEqual(w, 100, places=2)
        self.assertAlmostEqual(h, 60, places=2)
        self.assertEqual(len(polys), 3)
        # rect at x=5+5 (group translate), y=5, 40 mm square
        xs = [p[0] for p in polys[0]]
        self.assertAlmostEqual(min(xs), 10, places=2)
        self.assertAlmostEqual(max(xs), 50, places=2)

    def test_parse_rejects_garbage(self):
        with self.assertRaises(ValueError):
            knife.parse_digest(b"nope")


class TestGeometry(unittest.TestCase):
    def test_is_closed(self):
        self.assertTrue(knife.is_closed(square(0, 0, 10)))
        self.assertFalse(knife.is_closed([(0, 0), (10, 0), (10, 10)]))

    def test_signed_area_screen_clockwise_positive(self):
        # y-down screen: (0,0)->(10,0)->(10,10) turns clockwise on screen
        self.assertGreater(knife.signed_area(square(0, 0, 10)), 0)
        self.assertLess(knife.signed_area(square(0, 0, 10, ccw=True)), 0)

    def test_classify_auto_nesting(self):
        outer, hole, island = square(0, 0, 100), square(20, 20, 60), square(40, 40, 20)
        line = [(200, 0), (210, 0)]
        kinds = [i.kind for i in knife.classify([outer, hole, island, line], "auto")]
        self.assertEqual(kinds, ["shape", "hole", "shape", "line"])

    def test_classify_forced(self):
        polys = [square(0, 0, 100), square(20, 20, 60)]
        self.assertEqual([i.kind for i in knife.classify(polys, "shapes")], ["shape", "shape"])
        self.assertEqual([i.kind for i in knife.classify(polys, "holes")], ["hole", "hole"])

    def test_order_inner_first(self):
        items = knife.classify([square(0, 0, 100), square(20, 20, 60), square(200, 0, 10)], "auto")
        ordered = knife.order(items)
        self.assertEqual(ordered[0].kind, "hole")
        self.assertEqual(ordered[0].depth, 1)

    def test_orient(self):
        shape = knife.orient(square(0, 0, 10, ccw=True), "shape")
        hole = knife.orient(square(0, 0, 10), "hole")
        self.assertGreater(knife.signed_area(shape), 0)
        self.assertLess(knife.signed_area(hole), 0)

    def test_start_at_sharpest_corner(self):
        # closed polygon whose first point is mid-edge
        poly = [(5, 0), (10, 0), (10, 10), (0, 10), (0, 0), (5, 0)]
        start = knife.start_at_corner(poly, 30)
        self.assertIn(start[0], [(10, 0), (10, 10), (0, 10), (0, 0)])
        self.assertEqual(start[0], start[-1])
        self.assertEqual(len(start), 5)  # mid-edge point merged away (collinear)

    def test_tip_path_passes_and_overlap(self):
        tip = knife.tip_path(square(0, 0, 10), passes=2, overlap=3)
        length = sum(math.dist(a, b) for a, b in zip(tip, tip[1:]))
        self.assertAlmostEqual(length, 2 * 40 + 3, places=6)
        self.assertEqual(tip[0], (0, 0))
        self.assertAlmostEqual(tip[-1][0], 3)
        self.assertAlmostEqual(tip[-1][1], 0)

    def test_tip_path_open_line_single(self):
        self.assertEqual(knife.tip_path([(0, 0), (10, 0)], passes=1, overlap=5), [(0, 0), (10, 0)])

    def test_pivot_straight_line(self):
        piv = knife.pivot_path([(0, 0), (10, 0)], 0.5)
        self.assertEqual(piv[0], (0.5, 0))
        self.assertEqual(piv[-1], (10.5, 0))

    def test_pivot_corner_swivel_stays_at_offset(self):
        off = 0.5
        piv = knife.pivot_path([(0, 0), (10, 0), (10, 10)], off)
        # every swivel point sits exactly `off` from the corner
        arc = [p for p in piv if abs(math.dist(p, (10, 0)) - off) < 1e-9]
        self.assertGreaterEqual(len(arc), 9)  # 90° in <=10° steps -> >= 10 points
        self.assertEqual(piv[-1], (10, 10.5))
        # no reversal: pivot never moves backwards along x before the corner
        xs = [p[0] for p in piv[: piv.index(arc[0]) + 1]]
        self.assertEqual(xs, sorted(xs))

    def test_pivot_zero_offset_is_tip(self):
        tip = [(0, 0), (10, 0), (10, 10)]
        self.assertEqual(knife.pivot_path(tip, 0), tip)

    def test_tip_follows_line(self):
        # physical model of a trailing drag knife: the tip is dragged behind the pivot at distance `off`
        off = 1.0
        line = square(0, 0, 20)
        piv = knife.pivot_path(knife.tip_path(knife.start_at_corner(line, 30), 1, 2), off)
        tip = (piv[0][0] - off, piv[0][1])  # blade starts aligned with the first edge
        worst = 0
        for a, b in zip(piv, piv[1:]):
            n = max(1, int(math.dist(a, b) / 0.01))
            for k in range(1, n + 1):
                p = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                d = math.dist(p, tip)
                tip = (p[0] - off * (p[0] - tip[0]) / d, p[1] - off * (p[1] - tip[1]) / d)
                worst = max(worst, min(dist_point_segment(tip, q, r) for q, r in zip(line, line[1:])))
        self.assertLess(worst, 0.05)


class TestBuild(unittest.TestCase):
    def test_build_real_digest(self):
        svg, stats, _ = knife.build((FIX / "digest.svg").read_bytes(), {
            "cut_type": "auto", "cut_passes": 1, "blade_offset": 0.25, "cut_overlap": 2})
        self.assertEqual(stats, {"shapes": 1, "holes": 1, "lines": 1})
        w, h, polys = knife.parse_digest(svg)
        self.assertAlmostEqual(w, 100, places=2)
        self.assertEqual(len(polys), 3)
        self.assertIn(b'width="100.000mm"', svg)

    def test_build_preview_layers(self):
        cut, _, preview = knife.build((FIX / "digest.svg").read_bytes(), {
            "cut_type": "auto", "cut_passes": 1, "blade_offset": 0.25, "cut_overlap": 2})
        import xml.etree.ElementTree as ET
        root = ET.fromstring(preview)
        self.assertEqual(root.get("viewBox"), "0 0 100.000 60.000")
        groups = {g.get("class"): g for g in root.iter("{http://www.w3.org/2000/svg}g")}
        self.assertEqual(set(groups), {"line", "knife"})
        line = list(groups["line"])
        knife_paths = list(groups["knife"])
        self.assertEqual(len(line), 3)
        # knife layer is exactly the cut file's paths
        self.assertEqual([p.get("points") for p in knife_paths],
                         [p.get("points") for p in ET.fromstring(cut).iter("{http://www.w3.org/2000/svg}polyline")])
        # tip line of the closed square includes the overlap: longer than its 160 mm perimeter
        pts = [tuple(map(float, xy.split(","))) for xy in line[1].get("points").split()]
        length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
        self.assertAlmostEqual(length, 162, places=3)

    def test_build_empty_raises(self):
        empty = b'<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="1in" viewBox="0 0 1 1"></svg>'
        with self.assertRaisesRegex(ValueError, "Nothing to cut"):
            knife.build(empty, {"cut_type": "auto", "cut_passes": 1, "blade_offset": 0.25, "cut_overlap": 2})


if __name__ == "__main__":
    unittest.main()


def brute_classify(polys, cut_type):
    """Reference: every closed polygon tested against every probe."""
    closed = [p for p in polys if knife.is_closed(p)]
    out = []
    for pts in polys:
        depth = sum(1 for o in closed if o is not pts and knife._inside(pts[0], o[:-1]))
        out.append(depth)
    return out


def many_shapes():
    """5 000 1 mm squares in 50 frames, each frame holding 100 squares; frames inside one sheet border."""
    polys = [square(0, 0, 600)]
    for f in range(50):
        fx, fy = (f % 10) * 60 + 5, (f // 10) * 60 + 5
        polys.append(square(fx, fy, 50))
        for k in range(100):
            polys.append(square(fx + 2 + (k % 10) * 4.5, fy + 2 + (k // 10) * 4.5, 1))
    return polys


class TestSpeed(unittest.TestCase):
    def test_classify_matches_brute_force(self):
        polys = many_shapes()[:260]  # border, frames and squares, mixed depths
        self.assertEqual([i.depth for i in knife.classify(polys, "auto")], brute_classify(polys, "auto"))

    def test_classify_and_order_many_shapes_is_fast(self):
        import time
        polys = many_shapes()
        t = time.time()
        items = knife.order(knife.classify(polys, "auto"))
        self.assertLess(time.time() - t, 1.5)
        self.assertEqual(len(items), len(polys))
        depths = sorted({i.depth for i in items})
        self.assertEqual(depths, [0, 1, 2])
        # deepest first, and every item once
        self.assertEqual([i.depth for i in items], sorted((i.depth for i in items), reverse=True))

    def test_order_nearest_neighbour_unchanged(self):
        pts = [square(x, y, 1) for x, y in ((50, 0), (10, 0), (30, 0), (20, 0), (40, 0))]
        items = knife.order(knife.classify(pts, "auto"))
        self.assertEqual([i.points[0][0] for i in items], [10, 20, 30, 40, 50])


class TestKnifeJob(unittest.TestCase):
    def test_cli_writes_files_and_stats(self):
        import json
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            s = Path(d) / "s.json"
            s.write_text(json.dumps({"cut_type": "auto", "cut_passes": 1, "blade_offset": 0.25, "cut_overlap": 2}))
            r = subprocess.run([sys.executable, "-m", "axidraw_web.knife_job", str(FIX / "digest.svg"), str(s), d],
                               capture_output=True, text=True, cwd=Path(__file__).parents[1])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]), {"stats": {"shapes": 1, "holes": 1, "lines": 1}})
            self.assertTrue((Path(d) / "cut.svg").exists())
            self.assertIn(b'class="knife"', (Path(d) / "cut-preview.svg").read_bytes())

    def test_cli_nothing_to_cut(self):
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            empty = Path(d) / "e.svg"
            empty.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="1in" viewBox="0 0 1 1"></svg>')
            s = Path(d) / "s.json"
            s.write_text('{"cut_type": "auto", "cut_passes": 1, "blade_offset": 0.25, "cut_overlap": 2}')
            r = subprocess.run([sys.executable, "-m", "axidraw_web.knife_job", str(empty), str(s), d],
                               capture_output=True, text=True, cwd=Path(__file__).parents[1])
            self.assertEqual(r.returncode, 1)
            self.assertIn("Nothing to cut in this file.", r.stderr)
