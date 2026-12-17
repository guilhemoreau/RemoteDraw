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

    def test_old_auto_rotate_setting_migrates(self):
        import json, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"auto_rotate": False, "speed_pendown": 15}))
            s = settings.load(p)
            self.assertEqual((s["orientation"], s["speed_pendown"]), ("none", 15))
            p.write_text(json.dumps({"auto_rotate": True, "speed_pendown": 15}))
            self.assertEqual(settings.load(p)["orientation"], "auto")

    def test_rotation_degrees(self):
        self.assertEqual(settings.rotation({"orientation": "auto"}, 297, 420), 270)
        self.assertEqual(settings.rotation({"orientation": "auto"}, 420, 297), 0)
        self.assertEqual(settings.rotation({"orientation": "none"}, 297, 420), 0)
        self.assertEqual(settings.rotation({"orientation": "right"}, 100, 50), 90)
        self.assertEqual(settings.rotation({"orientation": "flip"}, 100, 50), 180)
        self.assertEqual(settings.rotation({"orientation": "left"}, 100, 50), 270)

    def test_error_names_key(self):
        with self.assertRaisesRegex(ValueError, "accel"):
            validate({"accel": 500})

    def test_to_args_flags(self):
        args = to_args(DEFAULTS)
        self.assertNotIn("--const_speed", args)
        self.assertNotIn("--no_rotate", args)  # orientation auto: axicli turns portrait pages
        i = args.index("--speed_pendown")
        self.assertEqual(args[i + 1], "25")
        self.assertIn("--const_speed", to_args(validate({"const_speed": True})))
        for o in ("none", "left", "right", "flip"):
            self.assertIn("--no_rotate", to_args(validate({"orientation": o})))

    def test_to_options(self):
        o = settings.to_options(DEFAULTS)
        self.assertEqual((o["speed_pendown"], o["auto_rotate"], o["const_speed"], o["pen_pos_down"]), (25, True, False, 30))
        self.assertFalse(set(o) & set(settings.CUT_ONLY))
        c = settings.to_options(validate({"cut_speed": 12, "cut_depth": 5}), "cut")
        self.assertEqual((c["speed_pendown"], c["pen_pos_down"], c["reordering"], c["copies"]), (12, 5, 4, 1))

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
        groups = [settings.BASIC_KEYS, settings.CUT_KEYS, settings.ADVANCED_KEYS]
        self.assertEqual(set().union(*groups), set(DEFAULTS))
        self.assertEqual(sum(map(len, groups)), len(DEFAULTS))
        self.assertIn("model", settings.ADVANCED_KEYS)

    def test_cut_defaults(self):
        self.assertEqual(
            {k: DEFAULTS[k] for k in ("cut_type", "cut_passes", "cut_speed", "cut_depth", "blade_offset", "cut_overlap")},
            {"cut_type": "auto", "cut_passes": 1, "cut_speed": 15, "cut_depth": 20, "blade_offset": 0.25, "cut_overlap": 2})

    def test_float_settings(self):
        self.assertEqual(validate({"blade_offset": 0.5})["blade_offset"], 0.5)
        self.assertEqual(validate({"blade_offset": 1})["blade_offset"], 1)
        for bad in ({"blade_offset": 2.5}, {"blade_offset": -0.1}, {"blade_offset": "0.3"}, {"cut_overlap": True}):
            with self.assertRaises(ValueError, msg=bad):
                validate(bad)

    def test_cut_type_choice(self):
        self.assertEqual(validate({"cut_type": "holes"})["cut_type"], "holes")
        with self.assertRaises(ValueError):
            validate({"cut_type": "both"})

    def test_to_args_skips_cut_keys(self):
        args = to_args(DEFAULTS)
        for k in ("--cut_type", "--cut_passes", "--blade_offset", "--cut_speed"):
            self.assertNotIn(k, args)

    def test_to_args_cut_mode(self):
        s = validate({"cut_speed": 12, "cut_depth": 5, "copies": 3, "reordering": 2, "speed_penup": 60})
        args = to_args(s, "cut")
        val = lambda k: args[args.index(k) + 1]
        self.assertEqual((val("--speed_pendown"), val("--pen_pos_down"), val("--copies"), val("--reordering"), val("--speed_penup")),
                         ("12", "5", "1", "4", "60"))


if __name__ == "__main__":
    unittest.main()
