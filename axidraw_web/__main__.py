"""Entry point: python -m axidraw_web --port 80 --data DIR --axicli PATH"""
import argparse
import shlex
import signal
import sys
import threading
from pathlib import Path

from .machine import Machine, usb_connected
from .runner import Runner
from .server import make_server


def main(argv=None):
    p = argparse.ArgumentParser(prog="axidraw_web")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--data", default=str(Path.home() / "axidraw-data"))
    p.add_argument("--axicli", default="axicli", help="axicli command (may include arguments)")
    args = p.parse_args(argv)

    machine = Machine()
    machine.warm()
    runner = Runner(Path(args.data), shlex.split(args.axicli), machine=machine, connected=usb_connected)
    server = make_server(runner, args.host, args.port)

    def stop(signum, frame):
        # Pause a running plot first so axicli saves its progress, then stop serving.
        def worker():
            runner.shutdown()
            server.shutdown()
        threading.Thread(target=worker, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"RemoteDraw on http://{args.host}:{args.port}/", flush=True)
    server.serve_forever()
    server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
