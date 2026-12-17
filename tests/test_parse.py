import unittest

from axidraw_web.parse import classify_exit, is_svg, parse_estimate, parse_progress, svg_size_mm, with_size, resume_moved, rotate_svg

NS = 'xmlns="http://www.w3.org/2000/svg"'


def svg(attrs):
    return f"<svg {NS} {attrs}></svg>".encode()


class TestSvg(unittest.TestCase):
    def test_svg_size_units(self):
        self.assertEqual(svg_size_mm(svg('width="100mm" height="50mm"')), (100, 50))
        w, _ = svg_size_mm(svg('width="4in" height="1in"'))
        self.assertAlmostEqual(w, 101.6)
        w, h = svg_size_mm(svg('width="96" height="96px"'))
        self.assertAlmostEqual(w, 25.4)
        self.assertAlmostEqual(h, 25.4)
        self.assertAlmostEqual(svg_size_mm(svg('width="10cm" height="1cm"'))[0], 100)
        w, h = svg_size_mm(svg('viewBox="0 0 96 192"'))
        self.assertAlmostEqual(w, 25.4)
        self.assertAlmostEqual(h, 50.8)
        self.assertIsNone(svg_size_mm(b"\x00garbage"))

    def test_illustrator_viewbox_is_points(self):
        # Illustrator exports a viewBox in points (72 per inch) and no width/height
        ai = (f'<?xml version="1.0"?><svg id="S" data-name="S" {NS} viewBox="0 0 841.89 1190.55"><path d="M0 0"/></svg>').encode()
        w, h = svg_size_mm(ai)
        self.assertAlmostEqual(w, 297, places=1)
        self.assertAlmostEqual(h, 420, places=1)

    def test_with_size_adds_mm_dimensions(self):
        ai = (f'<svg id="S" data-name="S" {NS} viewBox="0 0 841.89 1190.55"><path d="M0 0"/></svg>').encode()
        out = with_size(ai)
        self.assertIn(b'width="297.000mm"', out)
        self.assertIn(b'height="420.000mm"', out)
        for a, b in zip(svg_size_mm(out), svg_size_mm(ai)):
            self.assertAlmostEqual(a, b, places=2)
        self.assertIn(b'<path d="M0 0"/>', out)
        # px viewBox (Inkscape and others): 96 per inch
        self.assertIn(b'width="25.400mm"', with_size(svg('viewBox="0 0 96 96"')))
        # untouched when the size is already set, or when there is nothing to size from
        sized = svg('width="100mm" height="50mm" viewBox="0 0 100 50"')
        self.assertEqual(with_size(sized), sized)
        self.assertEqual(with_size(svg('')), svg(''))

    def test_is_svg(self):
        self.assertTrue(is_svg(svg('width="1mm" height="1mm"')))
        self.assertTrue(is_svg(b'<?xml version="1.0"?><svg/>'))
        for bad in (b"", b"hello", b"<html/>"):
            self.assertFalse(is_svg(bad), bad)


class TestResume(unittest.TestCase):
    def test_resume_moved(self):
        def doc(x, y, d):
            return f'<svg {NS}><plotdata last_x="{x}" last_y="{y}" pause_dist="{d}"/></svg>'.encode()
        self.assertTrue(resume_moved(doc("12.5", "3.0", "1000")))
        self.assertTrue(resume_moved(doc("0", "40", "0")))
        self.assertFalse(resume_moved(doc("0", "0", "0")))
        self.assertFalse(resume_moved(doc("0.0", "0.000", "-1")))
        self.assertFalse(resume_moved(f"<svg {NS}></svg>".encode()))
        self.assertFalse(resume_moved(b"garbage"))
        self.assertFalse(resume_moved(doc("x", "y", "z")))


class TestOutput(unittest.TestCase):
    def test_invalid_dimensions_is_error_despite_exit_zero(self):
        out = "This document does not have valid dimensions.\nThe page size should be in either millimeters (mm) or inches (in).\n"
        state, msg = classify_exit(0, out)
        self.assertEqual(state, "error")
        self.assertEqual(msg, "This file has no page size. Set its width and height in mm.")

    def test_parse_estimate(self):
        self.assertAlmostEqual(parse_estimate("Estimated print time: 7.234 Seconds\nLength"), 7.234)
        self.assertEqual(parse_estimate("Estimated print time: 0:42:13 (Hours, minutes, seconds)"), 2533)
        self.assertEqual(parse_estimate("Estimated print time: 3:05 (minutes, seconds)"), 185)
        self.assertIsNone(parse_estimate("nothing here"))

    def test_parse_progress(self):
        self.assertEqual(parse_progress(" 12%|##   | 3/25\r 64%|######"), 64)
        self.assertIsNone(parse_progress("no bar"))

    def test_classify_done(self):
        self.assertEqual(classify_exit(0, "whatever"), ("done", ""))

    def test_classify_keyboard_pause(self):
        self.assertEqual(classify_exit(1, "\nPlot paused by keyboard interrupt.\n"), ("paused", ""))

    def test_classify_button_pause(self):
        self.assertEqual(classify_exit(1, "Plot paused by button press.\n"), ("paused", ""))

    def test_classify_usb_lost(self):
        out = "Error: USB connection to AxiDraw lost. [Position: 3 mm]"
        self.assertEqual(classify_exit(1, out), ("paused", "USB connection to AxiDraw lost."))

    def test_classify_error(self):
        self.assertEqual(classify_exit(1, "Failed to connect to AxiDraw.\n"), ("error", "Failed to connect to AxiDraw."))

    def test_classify_error_empty(self):
        self.assertEqual(classify_exit(1, ""), ("error", "Plot failed."))


if __name__ == "__main__":
    unittest.main()


class TestRotate(unittest.TestCase):
    """rotate_svg turns the whole page clockwise by 90, 180 or 270 degrees."""
    SRC = (f'<svg {NS} width="100mm" height="50mm" viewBox="10 20 200 100">'
           '<path d="M10 20 L210 20"/></svg>').encode()

    @staticmethod
    def apply(m, x, y):
        a, b, c, d, e, f = m
        return (a * x + c * y + e, b * x + d * y + f)

    def matrix(self, out):
        import re
        m = re.search(rb'<g transform="matrix\(([^)]*)\)">', out)
        self.assertIsNotNone(m)
        return [float(v) for v in m.group(1).split(b",")]

    def test_zero_is_unchanged(self):
        self.assertEqual(rotate_svg(self.SRC, 0), self.SRC)

    def test_clockwise(self):
        out = rotate_svg(self.SRC, 90)
        self.assertEqual(svg_size_mm(out), (50, 100))
        self.assertIn(b'viewBox="0 0 100 200"', out)
        m = self.matrix(out)
        # top-left of the drawing goes to the top-right, top-right to the bottom-right
        self.assertEqual(self.apply(m, 10, 20), (100, 0))
        self.assertEqual(self.apply(m, 210, 20), (100, 200))
        self.assertIn(b'<path d="M10 20 L210 20"/></g></svg>', out)

    def test_counter_clockwise(self):
        out = rotate_svg(self.SRC, 270)
        self.assertEqual(svg_size_mm(out), (50, 100))
        m = self.matrix(out)
        self.assertEqual(self.apply(m, 10, 20), (0, 200))
        self.assertEqual(self.apply(m, 210, 20), (0, 0))

    def test_half_turn(self):
        out = rotate_svg(self.SRC, 180)
        self.assertEqual(svg_size_mm(out), (100, 50))
        m = self.matrix(out)
        self.assertEqual(self.apply(m, 10, 20), (200, 100))

    def test_no_viewbox_uses_px(self):
        out = rotate_svg(f'<svg {NS} width="96px" height="48px"><circle r="1"/></svg>'.encode(), 90)
        self.assertIn(b'viewBox="0 0 48 96"', out)
        self.assertIn(b'width="12.700mm"', out)
