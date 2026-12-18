"""Job state machine. One axicli child process at a time.

Kinds of child work:
  "plot"       - a plot or cut run (pause = SIGINT, axicli saves progress)
  "task"       - short hardware command (manual, return home); blocks other actions
  "background" - estimates and cut-path preparation; any action pre-empts it
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import settings as settings_mod
from .parse import classify_exit, is_svg, parse_estimate, parse_progress, resume_moved, rotate_svg, svg_size_mm, with_size

PERSISTED = ("state", "mode", "filename", "width_mm", "height_mm", "estimate_s", "elapsed_base", "progress",
             "message", "cut_ready", "cut_estimate_s", "cut_stats", "cut_message", "view")
VIEWS = ("plot", "cut")
PLOB_KEYS = {"model", "orientation", "reordering"}  # settings baked into digest.svg
LEVELS = (None, "cut", "plot", "full")  # how much background work a change needs, smallest first


def _max_level(a, b):
    return a if LEVELS.index(a) >= LEVELS.index(b) else b
MANUAL = {
    "pen_up": ("raise_pen", "Raising pen"),
    "pen_down": ("lower_pen", "Lowering pen"),
    "motors_off": ("disable_xy", "Turning motors off"),
    "home": ("walk_home", "Returning home"),
}
IDLE = ("ready", "done", "error")
UPLOADABLE = ("empty",) + IDLE


class Busy(Exception):
    """Action not possible in the current state. Message is one plain sentence."""


def clean_filename(name: str) -> str:
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = "".join(c for c in base if ord(c) >= 32 and ord(c) != 127).strip()
    return base[:120] or "drawing.svg"


LOG_MAX, LOG_KEEP = 400_000, 200_000
NICE = ["nice", "-n", "10"]  # background work must not slow a plot or the page
PKG_ROOT = str(Path(__file__).resolve().parents[1])


class Runner:
    def __init__(self, data_dir: Path, axicli: list, machine=None,
                 power_cmd=("sudo", "-n", "systemctl", "poweroff"), power_delay=1.0,
                 restart_cmd=("sudo", "-n", "systemctl", "restart", "axidraw-web"),
                 connected=lambda: None):
        self.connected = connected  # () -> True | False | None (unknown)
        self.machine = machine
        self.power_cmd, self.power_delay = list(power_cmd), power_delay
        self.restart_cmd = list(restart_cmd)
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.axicli = list(axicli)
        self.lock = threading.RLock()
        self.log_lock = threading.Lock()
        self.proc = None
        self.kind = None
        self.reader = None
        self.label = ""
        self.started_at = None
        self.pause_requested = False
        self.cancel_requested = False
        self.bg_steps = []
        self.bg_current = None
        self.bg_gen = 0
        self.stale = None  # None | "cut" | "plot" | "full": settings changed while a job ran
        self.settings = settings_mod.load(self.dir / "settings.json")
        self.st = {k: None for k in PERSISTED}
        self.st.update(state="empty", mode="plot", elapsed_base=0, message="", cut_ready=False, cut_message="",
                       view="plot")
        try:
            stored = json.loads((self.dir / "state.json").read_text())
            self.st.update({k: stored[k] for k in PERSISTED if k in stored})
        except (OSError, ValueError):
            pass
        self.recover()

    # ---- files -------------------------------------------------------
    current = property(lambda self: self.dir / "current.svg")
    resume_svg = property(lambda self: self.dir / "resume.svg")
    resume_tmp = property(lambda self: self.dir / "resume.tmp")
    digest_svg = property(lambda self: self.dir / "digest.svg")
    oriented = property(lambda self: self.dir / "oriented.svg")

    def source(self):
        """The drawing as it is to be plotted: current.svg, or a turned copy for a fixed orientation."""
        turn = 0
        if self.settings["orientation"] != "auto":
            turn = settings_mod.rotation(self.settings, self.st["width_mm"], self.st["height_mm"])
        if not turn:
            return self.current
        tag = f"<!-- turned {turn} -->".encode()
        try:
            if self.oriented.read_bytes().endswith(tag):
                return self.oriented
        except OSError:
            pass
        tmp = self.dir / "oriented.svg.tmp"
        tmp.write_bytes(rotate_svg(self.current.read_bytes(), turn) + tag)
        os.replace(tmp, self.oriented)
        return self.oriented
    cut_svg = property(lambda self: self.dir / "cut.svg")
    cut_preview = property(lambda self: self.dir / "cut-preview.svg")

    def job_file_for(self, mode):
        if mode == "cut":
            return self.cut_svg
        return self.digest_svg if self.digest_svg.exists() else self.source()

    def job_file(self):
        if self.st["mode"] == "cut":
            return self.cut_svg
        # the prepared Plob plots without re-reading the SVG; fall back when it is missing
        return self.digest_svg if self.digest_svg.exists() else self.source()

    # ---- state -------------------------------------------------------
    def recover(self):
        with self.lock:
            if self.st["state"] == "plotting":
                self.st["state"] = "paused" if self.resume_svg.exists() else "error"
                self.st["message"] = "Server restarted during plot."
            if self.st["state"] == "done":  # a finished job does not outlive a restart
                self.st.update(state="ready", progress=None, elapsed_base=0, message="")
            if self.st["state"] != "empty" and not self.current.exists():
                self.st.update(state="empty", filename=None, message="", cut_ready=False)
            if self.st["cut_ready"] and not (self.cut_svg.exists() and self.cut_preview.exists()):
                self.st["cut_ready"] = False
            self._save()
            if self.st["view"] not in VIEWS:
                self.st["view"] = "plot"
            if self.st["state"] in IDLE and (self._wants_cut() or self.st["estimate_s"] is None
                                             or not self.digest_svg.exists()):
                self._prepare("full")

    def _save(self):
        settings_mod.write_json_atomic(self.dir / "state.json", {k: self.st[k] for k in PERSISTED})

    def state(self) -> dict:
        connected = self.connected()
        with self.lock:
            out = dict(self.st)
            out["connected"] = connected
            elapsed = out.pop("elapsed_base") or 0
            if self.st["state"] == "plotting" and self.started_at:
                elapsed += time.time() - self.started_at
            out["elapsed_s"] = round(elapsed)
            est = self._estimate()
            if self.st["state"] == "plotting" and out["progress"] is None and est:
                out["progress"] = min(99, int(100 * elapsed / est))
            out["busy"] = self.kind == "task"
            out["background"] = self.kind == "background" or bool(self.bg_steps)
            out["busy_label"] = self.label if self.kind in ("task", "background") else ""
            return out

    def set_view(self, view: str) -> None:
        """The page's mode. The cut path is only prepared in cut view."""
        if view not in VIEWS:
            raise ValueError(f"view: unknown view {view!r}")
        with self.lock:
            if view == self.st["view"]:
                return
            self.st["view"] = view
            self._save()
            if view == "plot":
                cut_steps = (self._bg_build_cut, self._bg_estimate_cut)
                self.bg_steps = [f for f in self.bg_steps if f not in cut_steps]
                if self.bg_current in cut_steps:
                    remaining = self.bg_steps
                    self._stop_background()
                    self.bg_steps = remaining
                    self._next_background()
            elif self._wants_cut() and self.st["state"] in IDLE and self.kind in (None, "background"):
                if self.kind == "background" or self.bg_steps:
                    for f in self._cut_steps():
                        if f not in self.bg_steps and f != self.bg_current:
                            self.bg_steps.append(f)
                else:
                    self.bg_steps = self._cut_steps()
                    self._next_background()

    def _wants_cut(self):
        return self.st["view"] == "cut" and not self.st["cut_ready"]

    def _cut_steps(self):
        steps = [] if self.digest_svg.exists() else [self._bg_digest]
        return steps + [self._bg_build_cut, self._bg_estimate_cut]

    def get_settings(self) -> dict:
        with self.lock:
            return dict(self.settings)

    def set_settings(self, data: dict) -> dict:
        with self.lock:
            merged = settings_mod.validate({**self.settings, **data})
            changed = {k for k in merged if merged[k] != self.settings[k]}
            self.settings = merged
            settings_mod.save(self.dir / "settings.json", merged)
            if changed:
                if changed <= set(settings_mod.CUT_ONLY):
                    need = "cut"
                else:
                    need = "full" if changed & PLOB_KEYS else "plot"
                if self.st["state"] in IDLE and self.kind in (None, "background"):
                    self._prepare(_max_level(need, self.stale))
                    self.stale = None
                else:
                    self.stale = _max_level(need, self.stale)
            return dict(merged)

    # ---- command log -------------------------------------------------
    def _log(self, text: str) -> None:
        """Append to <data>/commands.log (trimmed) and echo the first line to the journal."""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{stamp}] {text.rstrip()}\n"
        print(entry.splitlines()[0], flush=True)
        path = self.dir / "commands.log"
        with self.log_lock:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(entry)
                if path.stat().st_size > LOG_MAX:
                    data = path.read_bytes()[-LOG_KEEP:]
                    path.write_bytes(data[data.find(b"\n") + 1:])
            except OSError:
                pass

    # ---- child processes ---------------------------------------------
    def _require_idle(self, keep_background=False):
        if self.kind == "plot":
            raise Busy("A job is running.")
        if self.kind == "task":
            raise Busy(f"{self.label or 'Busy'}, please wait.")
        if not keep_background:
            self._stop_background()

    def _stop_background(self):
        self.bg_gen += 1
        self.bg_steps = []
        self.bg_current = None
        if self.kind == "background":
            proc = self.proc
            self.proc, self.kind, self.label = None, None, ""
            if proc and proc.poll() is None:
                proc.kill()

    def _spawn(self, kind, label, args, on_exit, argv=None):
        """Child process: axicli + args, or an explicit argv. Background children run niced."""
        argv = list(argv) if argv is not None else self.axicli + args
        env = None
        if kind == "background":
            argv = NICE + argv
            env = {**os.environ, "PYTHONPATH": PKG_ROOT + os.pathsep + os.environ.get("PYTHONPATH", "")}
        self._log(f"{kind} {label}: $ " + " ".join(argv))
        proc = subprocess.Popen(
            argv, cwd=self.dir, stdin=subprocess.DEVNULL, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        self.proc, self.kind, self.label = proc, kind, label
        self.reader = threading.Thread(target=self._read, args=(proc, on_exit), daemon=True)
        self.reader.start()

    def _machine_ready(self):
        return self.machine is not None and getattr(self.machine, "ready", False)

    def _run_in_process(self, label, options, svg, on_exit):
        """Short command through the in-process Machine; same bookkeeping as a 'task' subprocess."""
        token = object()
        self.proc, self.kind, self.label = token, "task", label

        self._log(f"task {label}: in-process {options}")

        def work():
            code, message = self.machine.run(options, svg)
            self._log(f"task {label}: exit={code} {message}")
            with self.lock:
                if self.proc is not token:
                    return
                self.proc, self.kind, self.label = None, None, ""
                on_exit(code, message)
                self._save()
                self._after_task()
        threading.Thread(target=work, daemon=True).start()

    def _after_task(self):
        if self.st["state"] not in IDLE:
            return
        level = self.stale
        if self.st["estimate_s"] is None or not self.digest_svg.exists():
            level = _max_level(level, "plot")
        if self._wants_cut():
            level = _max_level(level, "cut")
        if level:
            self.stale = None
            self._prepare(level)

    def _read(self, proc, on_exit):
        chunks = []
        while True:
            data = proc.stdout.read1(4096)
            if not data:
                break
            text = data.decode("utf-8", "replace")
            chunks.append(text)
            pct = parse_progress(text)
            if pct is not None:
                with self.lock:
                    if self.proc is proc and self.kind == "plot":
                        self.st["progress"] = pct
        code = proc.wait()
        output = "".join(chunks)
        # keep progress bars short in the log: last frame of each carriage-return run
        lines = [l.split("\r")[-1] for l in output.splitlines() if l.strip()]
        self._log(f"exit={code}\n" + "\n".join("  " + l for l in lines[-40:]))
        with self.lock:
            if self.proc is not proc:
                return  # killed background work
            kind = self.kind
            self.proc, self.kind, self.label = None, None, ""
            on_exit(code, output)
            self._save()
            if kind == "background":
                self._next_background()
            else:
                self._after_task()

    # ---- background preparation ----------------------------------------
    def _prepare(self, level):
        """Background work after a change. level: "full" (file or Plob settings changed: new digest),
        "plot" (motion settings: new estimates), "cut" (cut settings: new cut path)."""
        self._stop_background()
        cut_view = self.st["view"] == "cut"
        steps = []
        if level == "full":
            self.digest_svg.unlink(missing_ok=True)
        if level in ("full", "plot"):
            if not self.digest_svg.exists():
                steps.append(self._bg_digest)
            steps.append(self._bg_estimate_plot)
            self.st["estimate_s"] = None
        rebuild_cut = level in ("full", "cut") or not self.st["cut_ready"]
        if rebuild_cut:
            self.st["cut_ready"] = False
            self.st["cut_stats"] = None
        self.st["cut_estimate_s"] = None
        if cut_view:
            if self._bg_digest not in steps and not self.digest_svg.exists():
                steps.append(self._bg_digest)
            if rebuild_cut:
                steps.append(self._bg_build_cut)
            steps.append(self._bg_estimate_cut)
        self.bg_steps = steps
        self._next_background()

    def _next_background(self):
        self.bg_current = None
        if self.bg_steps and self.kind is None:
            self.bg_current = self.bg_steps.pop(0)
            self.bg_current()

    def _bg_estimate_plot(self):
        def done(code, out):
            self.st["estimate_s"] = parse_estimate(out) if code == 0 else None
        args = [str(self.job_file_for("plot")), "--preview", "--report_time", "-o", os.devnull]
        self._spawn("background", "Estimating", args + settings_mod.to_args(self.settings), done)

    def _bg_digest(self):
        self.digest_svg.unlink(missing_ok=True)

        def done(code, out):
            if code != 0 or not self.digest_svg.exists():
                self.digest_svg.unlink(missing_ok=True)
                # the plot still works from the SVG; only the cut path needs the digest
                self.bg_steps = [f for f in self.bg_steps if f not in (self._bg_build_cut, self._bg_estimate_cut)]
                self.st["cut_message"] = classify_exit(1, out)[1]
        # The Plob: model sets the travel limits it is clipped to, rotation and path order are baked in.
        s = self.settings
        args = [str(self.source()), "--digest", "2", "-o", str(self.digest_svg), "--model", str(s["model"]),
                "--reordering", str(s["reordering"])]
        if s["orientation"] != "auto":
            args.append("--no_rotate")
        self._spawn("background", "Preparing file", args, done)

    def _bg_build_cut(self):
        """knife_job child process: killable like any other background step."""
        settings_file = self.dir / "cut-settings.json"
        settings_mod.write_json_atomic(settings_file, {k: self.settings[k] for k in settings_mod.CUT_ONLY})

        def done(code, out):
            lines = [l for l in out.strip().splitlines() if l.strip()]
            stats = None
            if code == 0 and lines:
                try:
                    stats = json.loads(lines[-1])["stats"]
                except (ValueError, KeyError, TypeError):
                    stats = None
            if stats is None:
                self.bg_steps = []
                message = lines[-1] if code != 0 and lines else "Unable to prepare the cut path."
                self.st.update(cut_ready=False, cut_stats=None, cut_message=message)
            else:
                self.st.update(cut_ready=True, cut_stats=stats, cut_message="")

        argv = [sys.executable, "-m", "axidraw_web.knife_job", str(self.digest_svg), str(settings_file), str(self.dir)]
        self._spawn("background", "Preparing cut", [], done, argv=argv)

    def _bg_estimate_cut(self):
        def done(code, out):
            self.st["cut_estimate_s"] = parse_estimate(out) if code == 0 else None
        args = [str(self.cut_svg), "--preview", "--report_time", "-o", os.devnull]
        self._spawn("background", "Estimating", args + settings_mod.to_args(self.settings, "cut"), done)

    # ---- actions -----------------------------------------------------
    def upload(self, filename: str, data: bytes) -> None:
        with self.lock:
            if self.st["state"] not in UPLOADABLE:
                raise Busy("Cancel or finish the current job first.")
            self._require_idle(keep_background=True)
            if not is_svg(data):
                raise Busy("This file is not an SVG.")
            self._stop_background()
            data = with_size(data)
            tmp = self.dir / "current.svg.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, self.current)
            for f in (self.resume_svg, self.digest_svg, self.cut_svg, self.cut_preview, self.oriented):
                f.unlink(missing_ok=True)
            size = svg_size_mm(data) or (None, None)
            self.st.update(state="ready", mode="plot", filename=clean_filename(filename), width_mm=size[0],
                           height_mm=size[1], elapsed_base=0, progress=None, message="",
                           cut_stats=None, cut_message="")
            self._prepare("full")
            self._save()

    def _start_job(self, args):
        self.resume_tmp.unlink(missing_ok=True)
        self.started_at = time.time()
        self.pause_requested = False
        self.cancel_requested = False
        self.st.update(state="plotting", message="", progress=None)
        tail = settings_mod.to_args(self.settings, self.st["mode"]) + ["-o", str(self.resume_tmp)]
        # --progress makes axicli simulate the whole remaining plot before moving (minutes on the Pi);
        # with an estimate the bar is drawn from elapsed time instead
        if not self._estimate():
            tail.append("--progress")
        self._spawn("plot", "", args + tail, self._job_exit)
        self._save()

    def _estimate(self):
        return self.st["cut_estimate_s"] if self.st["mode"] == "cut" else self.st["estimate_s"]

    def _job_exit(self, code, out):
        state, message = classify_exit(code, out)
        if state == "error" and self.pause_requested and not self.resume_tmp.exists():
            # Paused before axicli was ready: nothing was drawn by this run.
            state, message = ("paused" if self.resume_svg.exists() else "ready"), ""
        if self.resume_tmp.exists():
            os.replace(self.resume_tmp, self.resume_svg)
        if self.started_at:
            self.st["elapsed_base"] = (self.st["elapsed_base"] or 0) + time.time() - self.started_at
        self.started_at = None
        if state == "done":
            self.st["progress"] = 100
            self.resume_svg.unlink(missing_ok=True)
        self.st.update(state=state, message=message)
        if self.cancel_requested and state != "done":
            self.cancel_requested = False
            if self.resume_svg.exists():
                self.st.update(state="paused", message="")
                self._cancel_paused()
            else:
                self._clear_job()

    def _new_job(self, mode):
        state = self.st["state"]
        if state == "empty":
            raise Busy("Upload a file first.")
        if state == "paused":
            raise Busy("Resume or cancel the paused job first.")
        if state not in IDLE:
            raise Busy("A job is running.")
        if mode == "cut" and not (self.st["cut_ready"] and self.cut_svg.exists()):
            raise Busy(self.st["cut_message"] or "The cut path is still being prepared.")
        self._require_idle()
        self.st.update(mode=mode, elapsed_base=0)
        self._start_job([str(self.job_file())])

    def plot(self) -> None:
        with self.lock:
            self._new_job("plot")

    def cut(self) -> None:
        with self.lock:
            self._new_job("cut")

    def resume(self) -> None:
        with self.lock:
            if self.st["state"] != "paused" or not self.resume_svg.exists():
                raise Busy("There is no paused job.")
            self._require_idle()
            self._start_job([str(self.resume_svg), "--mode", "res_plot"])

    def pause(self) -> None:
        with self.lock:
            if self.kind != "plot" or not self.proc:
                raise Busy("Nothing is running.")
            self.pause_requested = True
            self.proc.send_signal(signal.SIGINT)

    def cancel(self) -> None:
        """Stop the job. While plotting: pause first. The carriage is sent home only when the
        position axicli saved shows it left Home; otherwise nothing is sent."""
        with self.lock:
            if self.st["state"] == "plotting" and self.kind == "plot" and self.proc:
                self._stop_background()
                self.cancel_requested = self.pause_requested = True
                self.proc.send_signal(signal.SIGINT)
                return
            if self.st["state"] != "paused":
                raise Busy("There is no job to cancel.")
            self._require_idle()
            self._cancel_paused()

    def _clear_job(self):
        self.resume_svg.unlink(missing_ok=True)
        self.st.update(state="ready", progress=None, elapsed_base=0, message="")

    def _cancel_paused(self):
        try:
            moved = resume_moved(self.resume_svg.read_bytes())
        except OSError:
            moved = False
        if not moved:
            self._log("cancel: carriage did not leave Home; no return move")
            self._clear_job()
            return

        def done(code, out):
            if code == 0 or not self.resume_svg.exists():
                self._clear_job()
            else:
                self.st["message"] = classify_exit(code, out)[1]

        if self._machine_ready():
            options = {**settings_mod.to_options(self.settings, self.st["mode"]), "mode": "res_home"}
            self._run_in_process("Returning home", options, self.resume_svg, done)
            return
        args = [str(self.resume_svg), "--mode", "res_home", "-o", os.devnull]
        self._spawn("task", "Returning home", args + settings_mod.to_args(self.settings, self.st["mode"]), done)

    def manual(self, cmd: str, overrides: dict = None) -> None:
        if cmd not in MANUAL:
            raise ValueError(f"cmd: unknown command {cmd!r}")
        with self.lock:
            if self.st["state"] in ("plotting", "paused"):
                raise Busy("Not available while a job is running or paused.")
            s = settings_mod.validate({**self.settings, **(overrides or {})})
            self._require_idle()
            manual_cmd, label = MANUAL[cmd]

            if self._machine_ready():
                options = {**settings_mod.to_options(s), "mode": "manual", "manual_cmd": manual_cmd}
                self._run_in_process(label, options, None, lambda code, msg: self.st.update(message=msg))
                return

            def done(code, out):
                self.st["message"] = "" if code == 0 else classify_exit(code, out)[1]

            self._spawn("task", label, ["--mode", "manual", "--manual_cmd", manual_cmd] + settings_mod.to_args(s), done)

    def poweroff(self) -> None:
        """Shut the Pi down. Refused while a job runs; a paused job survives and can be resumed after boot."""
        self._system(self.power_cmd, "Shutting down", "Pause the job before shutting down.")

    def restart(self) -> None:
        """Restart this server (systemd). Refused while a job runs; a paused job survives."""
        self._system(self.restart_cmd, "Restarting", "Pause the job before restarting the server.")

    def _system(self, cmd, label, refusal) -> None:
        with self.lock:
            if self.st["state"] == "plotting":
                raise Busy(refusal)
            self._require_idle()
            self.proc, self.kind, self.label = object(), "task", label
            self._save()
            self._log(f"system {label}: $ {' '.join(cmd)}")

            def later():
                time.sleep(self.power_delay)
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            threading.Thread(target=later, daemon=True).start()

    def shutdown(self, timeout: float = 60) -> None:
        with self.lock:
            proc, kind, reader = self.proc, self.kind, self.reader
            if kind == "background" or self.bg_steps:
                self._stop_background()  # killed; still wait for its reader so nothing writes afterwards
                timeout = min(timeout, 5)
            elif kind == "plot" and proc and proc.poll() is None:
                self.pause_requested = True
                proc.send_signal(signal.SIGINT)
        if reader and isinstance(proc, subprocess.Popen):
            reader.join(timeout)
