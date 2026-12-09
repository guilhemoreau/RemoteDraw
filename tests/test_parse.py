import unittest

from axidraw_web.parse import classify_exit, is_svg, parse_estimate, parse_progress, svg_size_mm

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

    def test_is_svg(self):
        self.assertTrue(is_svg(svg('width="1mm" height="1mm"')))
        self.assertTrue(is_svg(b'<?xml version="1.0"?><svg/>'))
        for bad in (b"", b"hello", b"<html/>"):
            self.assertFalse(is_svg(bad), bad)


class TestOutput(unittest.TestCase):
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
