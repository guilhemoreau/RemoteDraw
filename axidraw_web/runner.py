"""Plot state machine. One axicli child process at a time."""
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import settings as settings_mod
from .parse import classify_exit, is_svg, parse_estimate, parse_progress, svg_size_mm

PERSISTED = ("state", "filename", "width_mm", "height_mm", "estimate_s", "elapsed_base", "progress", "message")
MANUAL = {
    "pen_up": ("raise_pen", "Raising pen"),
    "pen_down": ("lower_pen", "Lowering pen"),
    "motors_off": ("disable_xy", "Turning motors off"),
    "home": ("walk_home", "Returning home"),
}
UPLOADABLE = ("empty", "ready", "done", "error")


class Busy(Exception):
    """Action not possible in the current state. Message is one plain sentence."""


def clean_filename(name: str) -> str:
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = "".join(c for c in base if ord(c) >= 32 and ord(c) != 127).strip()
    return base[:120] or "drawing.svg"


class Runner:
    def __init__(self, data_dir: Path, axicli: list):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.axicli = list(axicli)
        self.lock = threading.RLock()
        self.proc = None
        self.kind = None  # "plot" | "estimate" | "task"
        self.reader = None
        self.started_at = None
        self.busy_label = ""
        self.pause_requested = False
        self.settings = settings_mod.load(self.dir / "settings.json")
        self.st = {k: None for k in PERSISTED}
        self.st.update(state="empty", elapsed_base=0, message="")
        try:
            stored = json.loads((self.dir / "state.json").read_text())
            self.st.update({k: stored[k] for k in PERSISTED if k in stored})
        except (OSError, ValueError):
            pass
        self.recover()

    # ---- paths -------------------------------------------------------
    @property
    def current(self):
        return self.dir / "current.svg"

    @property
    def resume_svg(self):
        return self.dir / "resume.svg"

    @property
    def resume_tmp(self):
        return self.dir / "resume.tmp"

    # ---- state -------------------------------------------------------
    def recover(self):
        with self.lock:
            if self.st["state"] == "plotting":
                self.st["state"] = "paused" if self.resume_svg.exists() else "error"
                self.st["message"] = "Server restarted during plot."
            if self.st["state"] != "empty" and not self.current.exists():
                self.st.update(state="empty", filename=None, message="")
            self._save()

    def _save(self):
        settings_mod.write_json_atomic(self.dir / "state.json", {k: self.st[k] for k in PERSISTED})

    def state(self) -> dict:
        with self.lock:
            out = dict(self.st)
            elapsed = out.pop("elapsed_base") or 0
            if self.st["state"] == "plotting" and self.started_at:
                elapsed += time.time() - self.started_at
            out["elapsed_s"] = round(elapsed)
            out["busy"] = self.kind in ("estimate", "task")
            out["busy_label"] = self.busy_label if out["busy"] else ""
            return out

    def get_settings(self) -> dict:
        with self.lock:
            return dict(self.settings)

    def set_settings(self, data: dict) -> dict:
        with self.lock:
            merged = settings_mod.validate({**self.settings, **data})
            self.settings = merged
            settings_mod.save(self.dir / "settings.json", merged)
            if self.st["state"] in ("ready", "done") and self.kind in (None, "estimate"):
                self._estimate()
            return dict(merged)

    # ---- child processes ---------------------------------------------
    def _require_idle(self):
        if self.kind == "estimate":
            self._stop_estimate()
        if self.kind == "plot":
            raise Busy("A plot is running.")
        if self.kind == "task":
            raise Busy(f"{self.busy_label or 'Busy'}, please wait.")

    def _stop_estimate(self):
        proc = self.proc
        self.proc, self.kind, self.busy_label = None, None, ""
        if proc and proc.poll() is None:
            proc.kill()

    def _spawn(self, kind, label, args, on_exit):
        proc = subprocess.Popen(
            self.axicli + args, cwd=self.dir, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        self.proc, self.kind, self.busy_label = proc, kind, label
        self.reader = threading.Thread(target=self._read, args=(proc, on_exit), daemon=True)
        self.reader.start()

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
        with self.lock:
            if self.proc is not proc:
                return  # superseded (estimate killed)
            self.proc, self.kind, self.busy_label = None, None, ""
            on_exit(code, "".join(chunks))
            self._save()

    # ---- actions -----------------------------------------------------
    def upload(self, filename: str, data: bytes) -> None:
        with self.lock:
            if self.st["state"] not in UPLOADABLE:
                raise Busy("Cancel or finish the current plot first.")
            self._require_idle()
            if not is_svg(data):
                raise Busy("This file is not an SVG.")
            tmp = self.dir / "current.svg.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, self.current)
            self.resume_svg.unlink(missing_ok=True)
            size = svg_size_mm(data) or (None, None)
            self.st.update(state="ready", filename=clean_filename(filename), width_mm=size[0],
                           height_mm=size[1], estimate_s=None, elapsed_base=0, progress=None, message="")
            self._estimate()
            self._save()

    def _estimate(self):
        if self.kind == "estimate":
            self._stop_estimate()
        self.st["estimate_s"] = None

        def done(code, out):
            self.st["estimate_s"] = parse_estimate(out) if code == 0 else None

        args = [str(self.current), "--preview", "--report_time", "-o", os.devnull] + settings_mod.to_args(self.settings)
        self._spawn("estimate", "Estimating", args, done)

    def _start_plot(self, args):
        self.resume_tmp.unlink(missing_ok=True)
        self.started_at = time.time()
        self.pause_requested = False
        self.st.update(state="plotting", message="")
        self._spawn("plot", "", args + settings_mod.to_args(self.settings) + ["--progress", "-o", str(self.resume_tmp)], self._plot_exit)
        self._save()

    def _plot_exit(self, code, out):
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

    def plot(self) -> None:
        with self.lock:
            if self.st["state"] not in ("ready", "done", "error") or not self.current.exists():
                raise Busy("Upload a file first." if self.st["state"] == "empty" else "Resume or cancel the paused plot first."
                           if self.st["state"] == "paused" else "A plot is running.")
            self._require_idle()
            self.st.update(elapsed_base=0, progress=0)
            self._start_plot([str(self.current)])

    def resume(self) -> None:
        with self.lock:
            if self.st["state"] != "paused" or not self.resume_svg.exists():
                raise Busy("There is no paused plot.")
            self._require_idle()
            self._start_plot([str(self.resume_svg), "--mode", "res_plot"])

    def pause(self) -> None:
        with self.lock:
            if self.kind != "plot" or not self.proc:
                raise Busy("Nothing is plotting.")
            self.pause_requested = True
            self.proc.send_signal(signal.SIGINT)

    def cancel(self) -> None:
        with self.lock:
            if self.st["state"] != "paused":
                raise Busy("There is no paused plot.")
            self._require_idle()

            def done(code, out):
                if code == 0 or not self.resume_svg.exists():
                    self.resume_svg.unlink(missing_ok=True)
                    self.st.update(state="ready", progress=None, elapsed_base=0, message="")
                else:
                    self.st["message"] = classify_exit(code, out)[1]

            args = [str(self.resume_svg), "--mode", "res_home", "-o", os.devnull] + settings_mod.to_args(self.settings)
            self._spawn("task", "Returning home", args, done)

    def manual(self, cmd: str, overrides: dict = None) -> None:
        if cmd not in MANUAL:
            raise ValueError(f"cmd: unknown command {cmd!r}")
        with self.lock:
            if self.st["state"] in ("plotting", "paused"):
                raise Busy("Not available while a plot is running or paused.")
            s = settings_mod.validate({**self.settings, **(overrides or {})})
            self._require_idle()
            manual_cmd, label = MANUAL[cmd]

            def done(code, out):
                self.st["message"] = "" if code == 0 else classify_exit(code, out)[1]

            self._spawn("task", label, ["--mode", "manual", "--manual_cmd", manual_cmd] + settings_mod.to_args(s), done)

    def shutdown(self, timeout: float = 60) -> None:
        with self.lock:
            proc, kind, reader = self.proc, self.kind, self.reader
            if proc and proc.poll() is None:
                if kind == "plot":
                    self.pause_requested = True
                    proc.send_signal(signal.SIGINT)
                elif kind == "estimate":
                    self._stop_estimate()
                    return
        if reader and proc:
            reader.join(timeout)
