import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from axidraw_web import settings
from axidraw_web.runner import Busy, Runner

FAKE = [sys.executable, str(Path(__file__).with_name("fake_axicli.py"))]
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm"><path d="M0 0L10 10"/></svg>'


class FakeMachine:
    """In-process AxiDraw stand-in: records (options, svg) and answers with a fixed code."""
    def __init__(self, ready=True, code=0, delay=0.05):
        self.ready, self.code, self.delay, self.calls = ready, code, delay, []

    def run(self, options, svg=None):
        self.calls.append((dict(options), svg))
        time.sleep(self.delay)
        return self.code, ("" if self.code == 0 else "Failed to connect to AxiDraw.")


def wait_for(runner, pred, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        st = runner.state()
        if pred(st):
            return st
        time.sleep(0.02)
    raise AssertionError(f"timeout; last state {runner.state()}")


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "data"
        self.log = Path(self.tmp.name) / "log.jsonl"
        os.environ["FAKE_LOG"] = str(self.log)
        os.environ["FAKE_AXICLI"] = "done"
        os.environ.pop("FAKE_DIGEST", None)
        self.runners = []

    def tearDown(self):
        for r in self.runners:
            r.shutdown(5)
        self.tmp.cleanup()

    def runner(self, **kw):
        r = Runner(self.dir, FAKE, **kw)
        self.runners.append(r)
        return r

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text().splitlines()]

    def plot_calls(self):
        return [c for c in self.calls() if "--preview" not in c and "--mode" not in c and "--digest" not in c]

    def calls_with(self, flag, first_suffix=None):
        return [c for c in self.calls() if flag in c and (first_suffix is None or c[0].endswith(first_suffix))]

    def ready(self, behaviour="done", view="cut"):
        r = self.runner()
        r.set_view(view)
        r.upload("drawing.svg", SVG)
        wait_for(r, lambda s: not s["background"] and not s["busy"])
        os.environ["FAKE_AXICLI"] = behaviour
        return r

    def paused(self):
        r = self.ready("slow")
        r.plot()
        wait_for(r, lambda s: s["state"] == "plotting")
        time.sleep(0.2)
        r.pause()
        wait_for(r, lambda s: s["state"] == "paused")
        return r

    def test_state_reports_connection_live(self):
        plugged = [False]
        r = self.runner(connected=lambda: plugged[0])
        self.assertIs(r.state()["connected"], False)
        plugged[0] = True
        self.assertIs(r.state()["connected"], True)

    def test_connection_unknown_by_default(self):
        self.assertIsNone(self.runner().state()["connected"])

    def test_commands_are_logged(self):
        r = self.ready("done")
        r.plot()
        wait_for(r, lambda s: s["state"] == "done" and not s["background"] and not s["busy"])
        r.manual("pen_up")
        wait_for(r, lambda s: not s["busy"])
        log = (self.dir / "commands.log").read_text()
        self.assertIn("--speed_pendown", log)
        self.assertIn("100%", log)
        self.assertIn("raise_pen", log)
        self.assertIn("exit=0", log)

    def test_plot_view_never_builds_cut_path(self):
        r = self.ready("done", view="plot")
        st = r.state()
        self.assertFalse(st["cut_ready"])
        self.assertFalse(st["background"])
        self.assertAlmostEqual(st["estimate_s"], 7.234)
        self.assertFalse((self.dir / "cut.svg").exists())
        self.assertEqual(self.calls_with("--preview", "cut.svg"), [])

    def test_cut_view_builds_cut_path(self):
        r = self.ready("done", view="plot")
        r.set_view("cut")
        st = wait_for(r, lambda s: s["cut_ready"] and not s["background"])
        self.assertEqual(st["cut_stats"], {"shapes": 1, "holes": 1, "lines": 1})
        self.assertAlmostEqual(st["cut_estimate_s"], 7.234)
        self.assertEqual(st["view"], "cut")

    def test_back_to_plot_stops_cut_work(self):
        os.environ["FAKE_DIGEST"] = "slow"
        r = self.runner()
        r.set_view("cut")
        r.upload("drawing.svg", SVG)
        r.set_view("plot")
        st = wait_for(r, lambda s: not s["background"], timeout=10)
        self.assertFalse(st["cut_ready"])
        self.assertFalse((self.dir / "cut.svg").exists())
        self.assertEqual(self.calls_with("--preview", "cut.svg"), [])

    def test_set_view_rejects_unknown(self):
        with self.assertRaises(ValueError):
            self.runner().set_view("advanced")

    def test_view_survives_restart(self):
        r = self.runner()
        r.set_view("cut")
        r.shutdown(5)
        self.assertEqual(self.runner().state()["view"], "cut")

    def test_cut_build_is_killed_by_plot(self):
        os.environ["KNIFE_JOB_SLEEP"] = "3"
        try:
            r = self.runner()
            r.set_view("cut")
            r.upload("drawing.svg", SVG)
            wait_for(r, lambda s: s["busy_label"] == "Preparing cut" and r.kind == "background"
                     and "knife_job" in " ".join(getattr(r.proc, "args", [])), timeout=10)
            job = r.proc
            r.plot()
            self.assertIsNotNone(job.wait(2))  # killed, not left running beside the plot
            wait_for(r, lambda s: s["state"] == "done")
        finally:
            os.environ.pop("KNIFE_JOB_SLEEP", None)

    def test_background_runs_niced(self):
        r = self.ready("done", view="cut")
        log = (self.dir / "commands.log").read_text()
        self.assertIn("nice -n 10", log)
        self.assertIn("axidraw_web.knife_job", log)

    def test_plot_and_estimate_read_plob(self):
        r = self.ready("done", view="plot")
        self.assertTrue(self.calls_with("--digest"))
        digest = self.calls_with("--digest")[-1]
        self.assertEqual(digest[digest.index("--reordering") + 1], "0")
        self.assertTrue(self.calls_with("--preview", "digest.svg"))
        self.assertEqual(self.calls_with("--preview", "current.svg"), [])
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        self.assertTrue(self.plot_calls()[-1][0].endswith("digest.svg"))

    def test_plob_rebuilt_on_model_change_not_on_speed(self):
        r = self.ready("done", view="plot")
        n = len(self.calls_with("--digest"))
        e = len(self.calls_with("--preview", "digest.svg"))
        r.set_settings({"speed_pendown": 40})
        wait_for(r, lambda s: not s["background"])
        self.assertEqual(len(self.calls_with("--digest")), n)
        self.assertEqual(len(self.calls_with("--preview", "digest.svg")), e + 1)
        r.set_settings({"model": 2})
        wait_for(r, lambda s: not s["background"])
        self.assertEqual(len(self.calls_with("--digest")), n + 1)

    def test_plot_falls_back_without_plob(self):
        os.environ["FAKE_DIGEST"] = "fail"
        r = self.ready("done", view="plot")
        self.assertAlmostEqual(r.state()["estimate_s"], 7.234)
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        self.assertTrue(self.plot_calls()[-1][0].endswith("current.svg"))

    def plotting(self):
        r = self.ready("slow")
        r.plot()
        wait_for(r, lambda s: s["state"] == "plotting")
        time.sleep(0.2)
        return r

    def test_cancel_while_plotting_returns_home_once(self):
        r = self.plotting()
        r.cancel()
        st = wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
        self.assertEqual(len(self.calls_with("res_home")), 1)
        self.assertFalse((self.dir / "resume.svg").exists())
        self.assertIsNone(st["progress"])

    def test_cancel_before_motion_sends_nothing(self):
        os.environ["FAKE_POS"] = "0,0,0"
        try:
            r = self.plotting()
            r.cancel()
            wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
            self.assertEqual(self.calls_with("res_home"), [])
        finally:
            os.environ.pop("FAKE_POS", None)

    def test_cancel_during_startup_sends_nothing(self):
        r = self.ready("slowstart")
        r.plot()
        wait_for(r, lambda s: s["state"] == "plotting")
        r.cancel()
        st = wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
        self.assertEqual(self.calls_with("res_home"), [])
        self.assertEqual(st["message"], "")

    def test_cancel_paused_at_origin_skips_home(self):
        os.environ["FAKE_POS"] = "0,0,0"
        try:
            r = self.paused()
            r.cancel()
            wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
            self.assertEqual(self.calls_with("res_home"), [])
            self.assertFalse((self.dir / "resume.svg").exists())
        finally:
            os.environ.pop("FAKE_POS", None)

    def test_cancel_when_idle_is_refused(self):
        r = self.ready("done")
        with self.assertRaises(Busy):
            r.cancel()

    def test_progress_unknown_without_estimate(self):
        r = self.ready("slowstart")
        r.st["estimate_s"] = None
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "plotting")
        self.assertIsNone(st["progress"])
        end = time.time() + 5
        while not self.plot_calls() and time.time() < end:
            time.sleep(0.02)
        self.assertIn("--progress", self.plot_calls()[-1])  # axicli sizes its own bar

    def test_progress_from_time_with_estimate(self):
        r = self.ready("slowstart")  # prints no progress of its own
        r.plot()
        wait_for(r, lambda s: s["state"] == "plotting")
        time.sleep(0.8)
        st = r.state()
        self.assertGreater(st["progress"], 5)  # 0.8 s of a 7.234 s estimate
        self.assertLess(st["progress"], 20)

    def test_resume_skips_dry_run(self):
        self.paused()
        r = self.runners[-1]
        os.environ["FAKE_AXICLI"] = "done"
        r.resume()
        wait_for(r, lambda s: s["state"] == "done")
        argv = [c for c in self.calls() if "res_plot" in c][-1]
        self.assertNotIn("--progress", argv)

    def test_initial_empty(self):
        self.assertEqual(self.runner().state()["state"], "empty")

    def test_upload_sets_ready_size_estimate(self):
        r = self.runner()
        r.set_view("cut")
        r.upload("drawing.svg", SVG)
        st = r.state()
        self.assertEqual(st["state"], "ready")
        self.assertAlmostEqual(st["width_mm"], 100)
        self.assertEqual(st["mode"], "plot")
        st = wait_for(r, lambda s: not s["background"])
        self.assertAlmostEqual(st["estimate_s"], 7.234)
        self.assertTrue(st["cut_ready"])
        self.assertAlmostEqual(st["cut_estimate_s"], 7.234)
        self.assertEqual(st["cut_stats"], {"shapes": 1, "holes": 1, "lines": 1})
        self.assertTrue((self.dir / "cut.svg").exists())
        self.assertIn(b'class="knife"', (self.dir / "cut-preview.svg").read_bytes())

    def test_upload_rejects_non_svg(self):
        r = self.runner()
        with self.assertRaises(Busy):
            r.upload("x.svg", b"hello")
        self.assertEqual(r.state()["state"], "empty")

    def test_upload_sanitises_filename(self):
        r = self.runner()
        r.upload("../../etc/My Drawing é.svg", SVG)
        self.assertEqual(r.state()["filename"], "My Drawing é.svg")
        self.assertTrue((self.dir / "current.svg").exists())
        self.assertFalse((Path(self.tmp.name) / "etc").exists())
        r.upload("a\\b\x07" + "x" * 200, SVG)
        name = r.state()["filename"]
        self.assertLessEqual(len(name), 120)
        self.assertNotIn("\\", name)
        self.assertNotIn("\x07", name)
        r.upload("///", SVG)
        self.assertEqual(r.state()["filename"], "drawing.svg")

    def test_plot_done(self):
        r = self.ready("done")
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "done")
        self.assertEqual(st["progress"], 100)
        argv = self.plot_calls()[-1]
        self.assertNotIn("--progress", argv)  # estimate known: no dry run before moving
        self.assertTrue(argv[argv.index("-o") + 1].endswith("resume.tmp"))

    def test_plot_uses_settings(self):
        r = self.ready("done")
        r.set_settings({"speed_pendown": 40})
        wait_for(r, lambda s: not s["background"])
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        argv = self.plot_calls()[-1]
        i = argv.index("--speed_pendown")
        self.assertEqual(argv[i + 1], "40")

    def test_pause_and_resume(self):
        r = self.paused()
        self.assertTrue((self.dir / "resume.svg").exists())
        os.environ["FAKE_AXICLI"] = "done"
        r.resume()
        wait_for(r, lambda s: s["state"] == "done")
        argv = self.calls()[-1]
        self.assertEqual(argv[argv.index("--mode") + 1], "res_plot")
        self.assertTrue(argv[0].endswith("resume.svg"))

    def test_button_pause(self):
        r = self.ready("button")
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "paused")
        self.assertEqual(st["message"], "")

    def test_usb_lost_is_paused(self):
        r = self.ready("usb")
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "paused")
        self.assertEqual(st["message"], "USB connection to AxiDraw lost.")

    def test_plot_error(self):
        r = self.ready("fail")
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "error")
        self.assertEqual(st["message"], "Failed to connect to AxiDraw.")
        os.environ["FAKE_AXICLI"] = "done"
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")

    def test_double_plot_rejected(self):
        r = self.ready("slow")
        r.plot()
        with self.assertRaises(Busy):
            r.plot()
        wait_for(r, lambda s: (s["progress"] or 0) > 0)
        self.assertEqual(len(self.plot_calls()), 1)

    def test_upload_while_plotting_rejected(self):
        r = self.ready("slow")
        r.plot()
        with self.assertRaises(Busy):
            r.upload("b.svg", SVG)

    def test_cancel(self):
        r = self.paused()
        r.cancel()
        wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
        self.assertFalse((self.dir / "resume.svg").exists())
        self.assertIn("res_home", self.calls()[-1])

    def test_manual_override(self):
        r = self.ready("done")
        r.manual("pen_down", {"pen_pos_down": 20})
        wait_for(r, lambda s: not s["busy"])
        argv = self.calls()[-1]
        self.assertEqual(argv[argv.index("--manual_cmd") + 1], "lower_pen")
        self.assertEqual(argv[argv.index("--pen_pos_down") + 1], "20")
        self.assertEqual(r.get_settings()["pen_pos_down"], settings.DEFAULTS["pen_pos_down"])

    def test_manual_unknown(self):
        with self.assertRaises(ValueError):
            self.runner().manual("dance")

    def test_manual_rejected_while_plotting(self):
        r = self.ready("slow")
        r.plot()
        with self.assertRaises(Busy):
            r.manual("pen_up")
        wait_for(r, lambda s: (s["progress"] or 0) > 0)
        r.shutdown(5)
        wait_for(r, lambda s: s["state"] == "paused")
        with self.assertRaises(Busy):
            r.manual("home")

    def test_recover_plotting_with_resume(self):
        self.dir.mkdir(parents=True)
        (self.dir / "state.json").write_text(json.dumps({"state": "plotting", "filename": "a.svg", "busy": True}))
        (self.dir / "resume.svg").write_text("<svg/>")
        (self.dir / "current.svg").write_bytes(SVG)
        st = self.runner().state()
        self.assertEqual(st["state"], "paused")
        self.assertEqual(st["message"], "Server restarted during plot.")
        self.assertFalse(st["busy"])

    def test_recover_plotting_without_resume(self):
        self.dir.mkdir(parents=True)
        (self.dir / "state.json").write_text(json.dumps({"state": "plotting"}))
        (self.dir / "current.svg").write_bytes(SVG)
        self.assertEqual(self.runner().state()["state"], "error")

    def test_shutdown_pauses_running_plot(self):
        r = self.ready("slow")
        r.plot()
        wait_for(r, lambda s: s["state"] == "plotting")
        time.sleep(0.2)
        r.shutdown(5)
        self.assertEqual(r.state()["state"], "paused")
        self.assertTrue((self.dir / "resume.svg").exists())

    def test_pause_before_start_returns_to_ready(self):
        r = self.ready("slowstart")
        r.plot()
        r.pause()
        st = wait_for(r, lambda s: s["state"] != "plotting")
        self.assertEqual((st["state"], st["message"]), ("ready", ""))

    def test_early_pause_on_resume_stays_paused(self):
        r = self.paused()
        os.environ["FAKE_AXICLI"] = "slowstart"
        r.resume()
        r.pause()
        st = wait_for(r, lambda s: s["state"] != "plotting")
        self.assertEqual(st["state"], "paused")
        self.assertTrue((self.dir / "resume.svg").exists())

    def test_cut_runs_cut_file_with_cut_args(self):
        r = self.ready("done")
        r.cut()
        st = wait_for(r, lambda s: s["state"] == "done")
        self.assertEqual(st["mode"], "cut")
        argv = self.plot_calls()[-1]
        self.assertTrue(argv[0].endswith("cut.svg"))
        val = lambda k: argv[argv.index(k) + 1]
        self.assertEqual((val("--speed_pendown"), val("--pen_pos_down"), val("--reordering"), val("--copies")),
                         ("15", "20", "4", "1"))

    def test_cut_resume_uses_cut_args(self):
        r = self.ready("slow")
        r.cut()
        wait_for(r, lambda s: (s["progress"] or 0) > 0)
        r.pause()
        wait_for(r, lambda s: s["state"] == "paused")
        os.environ["FAKE_AXICLI"] = "done"
        r.resume()
        st = wait_for(r, lambda s: s["state"] == "done")
        self.assertEqual(st["mode"], "cut")
        argv = self.calls()[-1]
        self.assertEqual(argv[argv.index("--mode") + 1], "res_plot")
        self.assertEqual(argv[argv.index("--pen_pos_down") + 1], "20")

    def test_plot_after_cut_is_plot_mode(self):
        r = self.ready("done")
        r.cut()
        wait_for(r, lambda s: s["state"] == "done")
        r.plot()
        st = wait_for(r, lambda s: s["state"] == "done" and s["mode"] == "plot")
        self.assertTrue(self.plot_calls()[-1][0].endswith("digest.svg"))

    def test_nothing_to_cut(self):
        os.environ["FAKE_DIGEST"] = "empty"
        r = self.ready("done")
        st = r.state()
        self.assertFalse(st["cut_ready"])
        self.assertEqual(st["cut_message"], "Nothing to cut in this file.")
        with self.assertRaises(Busy):
            r.cut()
        r.plot()  # plotting still works
        wait_for(r, lambda s: s["state"] == "done")

    def test_digest_failure_message(self):
        os.environ["FAKE_DIGEST"] = "fail"
        st = self.ready("done").state()
        self.assertFalse(st["cut_ready"])
        self.assertEqual(st["cut_message"], "Unable to parse SVG.")

    def test_digest_uses_machine_model_and_rotation(self):
        r = self.runner()
        r.set_view("cut")
        r.set_settings({"model": 2, "orientation": "none"})
        r.upload("a.svg", SVG)
        wait_for(r, lambda s: not s["background"])
        call = self.calls_with("--digest")[-1]
        self.assertEqual(call[call.index("--model") + 1], "2")
        self.assertIn("--no_rotate", call)

    def test_cut_settings_rebuild_without_digest(self):
        r = self.ready("done")
        before = (len(self.calls_with("--digest")), len(self.calls_with("--preview", "current.svg")),
                  len(self.calls_with("--preview", "cut.svg")))
        old = (self.dir / "cut.svg").read_bytes()
        r.set_settings({"blade_offset": 0.5})
        wait_for(r, lambda s: not s["background"])
        after = (len(self.calls_with("--digest")), len(self.calls_with("--preview", "current.svg")),
                 len(self.calls_with("--preview", "cut.svg")))
        self.assertEqual(after, (before[0], before[1], before[2] + 1))
        self.assertNotEqual((self.dir / "cut.svg").read_bytes(), old)

    def test_cut_settings_changed_during_job_rebuild_after(self):
        r = self.ready("slow")
        old = (self.dir / "cut.svg").read_bytes()
        r.plot()
        wait_for(r, lambda s: (s["progress"] or 0) > 0)
        r.set_settings({"blade_offset": 0.5})
        os.environ["FAKE_AXICLI"] = "done"
        r.pause()
        wait_for(r, lambda s: s["state"] == "paused")
        r.cancel()
        st = wait_for(r, lambda s: s["state"] == "ready" and s["cut_ready"] and not s["background"] and not s["busy"])
        self.assertNotEqual((self.dir / "cut.svg").read_bytes(), old)

    def test_plot_preempts_background(self):
        r = self.runner()
        r.upload("drawing.svg", SVG)
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        # plot view: the interrupted estimate comes back, no cut path
        st = wait_for(r, lambda s: s["estimate_s"] is not None and not s["background"])
        self.assertFalse(st["cut_ready"])
        r.set_view("cut")
        r.upload("drawing.svg", SVG)
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        # interrupted preparation resumes once the plot is over
        st = wait_for(r, lambda s: s["cut_ready"] and not s["background"])
        self.assertAlmostEqual(st["estimate_s"], 7.234)

    def test_cut_waits_for_cut_path(self):
        r = self.runner()
        r.upload("drawing.svg", SVG)
        with self.assertRaisesRegex(Busy, "cut path"):
            r.cut()

    def test_start_prepares_missing_cut(self):
        r = self.ready("done")
        r.shutdown(5)
        (self.dir / "cut.svg").unlink()
        r2 = self.runner()
        st = wait_for(r2, lambda s: s["cut_ready"] and not s["background"])
        self.assertTrue((self.dir / "cut.svg").exists())

    def test_start_prepares_missing_preview(self):
        r = self.ready("done")
        r.shutdown(5)
        (self.dir / "cut-preview.svg").unlink()
        r2 = self.runner()
        wait_for(r2, lambda s: s["cut_ready"] and not s["background"] and (self.dir / "cut-preview.svg").exists())

    def test_manual_uses_machine(self):
        m = FakeMachine()
        r = self.runner(machine=m)
        r.manual("pen_down", {"pen_pos_down": 20})
        self.assertTrue(r.state()["busy"])
        wait_for(r, lambda s: not s["busy"])
        opts, svg = m.calls[-1]
        self.assertEqual((opts["mode"], opts["manual_cmd"], opts["pen_pos_down"], svg), ("manual", "lower_pen", 20, None))
        self.assertFalse(self.calls_with("--manual_cmd"))  # no subprocess

    def test_manual_machine_error(self):
        r = self.runner(machine=FakeMachine(code=101))
        r.manual("pen_up")
        st = wait_for(r, lambda s: not s["busy"])
        self.assertEqual(st["message"], "Failed to connect to AxiDraw.")

    def test_manual_falls_back_when_machine_not_ready(self):
        r = self.runner(machine=FakeMachine(ready=False))
        r.manual("pen_up")
        wait_for(r, lambda s: not s["busy"])
        self.assertTrue(self.calls_with("--manual_cmd"))

    def test_cancel_uses_machine(self):
        m = FakeMachine()
        r = self.paused()
        r.machine = m
        r.cancel()
        st = wait_for(r, lambda s: s["state"] == "ready" and not s["busy"])
        opts, svg = m.calls[-1]
        self.assertEqual(opts["mode"], "res_home")
        self.assertTrue(str(svg).endswith("resume.svg"))
        self.assertFalse((self.dir / "resume.svg").exists())

    def test_poweroff_refused_while_plotting(self):
        r = self.ready("slow")
        r.plot()
        with self.assertRaises(Busy):
            r.poweroff()

    def test_digest_of_turned_page(self):
        r = self.runner()
        r.set_settings({"orientation": "right"})
        r.upload("a.svg", SVG)
        wait_for(r, lambda s: not s["background"])
        call = self.calls_with("--digest")[-1]
        self.assertTrue(call[0].endswith("oriented.svg"))
        self.assertIn("--no_rotate", call)
        self.assertIn(b"matrix(0,1,-1,0", (self.dir / "oriented.svg").read_bytes())

    def test_orientation_change_redoes_digest(self):
        r = self.ready("done", view="plot")
        before = len(self.calls_with("--digest"))
        r.set_settings({"orientation": "flip"})
        wait_for(r, lambda s: not s["background"])
        self.assertEqual(len(self.calls_with("--digest")), before + 1)

    def test_restart_refused_while_plotting(self):
        r = self.ready("slow")
        r.plot()
        with self.assertRaises(Busy):
            r.restart()

    def test_restart_runs_command(self):
        marker = Path(self.tmp.name) / "restarted"
        r = Runner(self.dir, FAKE, restart_cmd=[sys.executable, "-c", f"open({str(marker)!r}, 'w')"], power_delay=0)
        self.runners.append(r)
        r.restart()
        end = time.time() + 5
        while not marker.exists() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(marker.exists())
        self.assertEqual(r.state()["busy_label"], "Restarting")

    def test_poweroff_runs_command(self):
        marker = Path(self.tmp.name) / "off"
        r = Runner(self.dir, FAKE, power_cmd=[sys.executable, "-c", f"open({str(marker)!r}, 'w')"], power_delay=0)
        self.runners.append(r)
        r.poweroff()
        end = time.time() + 5
        while not marker.exists() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(marker.exists())
        self.assertEqual(r.state()["busy_label"], "Shutting down")

    def test_state_persists(self):
        r = self.ready("done")
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        r2 = Runner(self.dir, FAKE)
        self.runners.append(r2)
        st = r2.state()
        # a finished job is cleared on restart: file kept, ready to plot again, no progress bar
        self.assertEqual((st["state"], st["progress"], st["elapsed_s"]), ("ready", None, 0))
        self.assertEqual(st["filename"], "drawing.svg")

    def test_new_upload_clears_finished_job(self):
        r = self.ready("done")
        r.plot()
        wait_for(r, lambda s: s["state"] == "done")
        r.upload("other.svg", SVG)
        st = r.state()
        self.assertEqual((st["state"], st["progress"], st["elapsed_s"]), ("ready", None, 0))


if __name__ == "__main__":
    unittest.main()
