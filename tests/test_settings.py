import json
import tempfile
import unittest
from pathlib import Path

from axidraw_web import settings
from axidraw_web.settings import DEFAULTS, load, save, to_args, validate


class TestSettings(unittest.TestCase):
    def test_defaults_round_trip(self):
        self.assertEqual(validate({}), DEFAULTS)

    def test_partial_merge(self):
        s = validate({"speed_pendown": 40})
        self.assertEqual(s["speed_pendown"], 40)
        for k, v in DEFAULTS.items():
            if k != "speed_pendown":
                self.assertEqual(s[k], v)

    def test_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            validate({"accel": 0})
        with self.assertRaises(ValueError):
            validate({"pen_pos_up": 101})

    def test_rejects_unknown_key(self):
        with self.assertRaises(ValueError):
            validate({"foo": 1})

    def test_rejects_bad_type(self):
        for bad in ({"copies": "3"}, {"const_speed": 1}, {"accel": True}):
            with self.assertRaises(ValueError, msg=bad):
                validate(bad)

    def test_reordering_values(self):
        with self.assertRaises(ValueError):
            validate({"reordering": 3})
        self.assertEqual(validate({"reordering": 4})["reordering"], 4)

    def test_error_names_key(self):
        with self.assertRaisesRegex(ValueError, "accel"):
            validate({"accel": 500})

    def test_to_args_flags(self):
        args = to_args(DEFAULTS)
        self.assertNotIn("--const_speed", args)
        self.assertNotIn("--no_rotate", args)
        i = args.index("--speed_pendown")
        self.assertEqual(args[i + 1], "25")
        self.assertIn("--const_speed", to_args(validate({"const_speed": True})))
        self.assertIn("--no_rotate", to_args(validate({"auto_rotate": False})))

    def test_load_missing_and_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            self.assertEqual(load(p), DEFAULTS)
            p.write_text("{not json")
            self.assertEqual(load(p), DEFAULTS)
            s = validate({"accel": 50})
            save(p, s)
            self.assertEqual(load(p), s)
            self.assertEqual(json.loads(p.read_text())["accel"], 50)

    def test_key_groups_cover_defaults(self):
        self.assertEqual(set(settings.BASIC_KEYS) | set(settings.ADVANCED_KEYS), set(DEFAULTS))


if __name__ == "__main__":
    unittest.main()
