"""In-process AxiDraw for short commands (pen, motors, home).

Starting axicli costs ~7 s on a Pi 1, almost all of it Python imports. The server imports pyaxidraw
once, in the background, then runs manual / res_home commands in-process in ~0.3 s.
Plots and cuts still run as axicli subprocesses (pause = SIGINT, crash isolation).
"""
import threading

MESSAGES = {
    101: "Failed to connect to AxiDraw.",
    104: "USB connection to AxiDraw lost.",
}


class Machine:
    def __init__(self):
        self.axidraw = None
        self.ready = False

    def warm(self):
        """Import pyaxidraw in a background thread. Stays not ready if it isn't installed."""
        def load():
            try:
                from pyaxidraw import axidraw
            except Exception:
                return
            self.axidraw = axidraw
            self.ready = True
        threading.Thread(target=load, daemon=True).start()

    def run(self, options: dict, svg=None):
        """Run one AxiDraw command with the given options. Returns (error code, message)."""
        ad = self.axidraw.AxiDraw()
        ad.plot_setup(str(svg) if svg else None)
        for key, value in options.items():
            setattr(ad.options, key, value)
        try:
            ad.plot_run()
        except Exception as e:  # keep the server alive whatever the library does
            return 1, str(e) or "Command failed."
        code = ad.errors.code
        return code, "" if code == 0 else MESSAGES.get(code, "Command failed.")
