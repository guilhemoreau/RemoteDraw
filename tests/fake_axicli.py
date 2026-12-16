"""Stand-in for axicli in tests. Behaviour from env FAKE_AXICLI; argv logged to FAKE_LOG."""
import json
import os
import signal
import sys
import time

args = sys.argv[1:]
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps(args) + "\n")

out_file = args[args.index("-o") + 1] if "-o" in args else None
mode = args[args.index("--mode") + 1] if "--mode" in args else "plot"
behaviour = os.environ.get("FAKE_AXICLI", "done")


def write_output():
    """Like axicli's output file: the plot with a plotdata element holding the carriage position."""
    if out_file and out_file != "/dev/null":
        x, y, dist = os.environ.get("FAKE_POS", "12.5,3.0,1000").split(",")
        with open(out_file, "w") as f:
            f.write(f'<svg xmlns="http://www.w3.org/2000/svg"><plotdata last_x="{x}" last_y="{y}" '
                    f'pause_dist="{dist}" pause_ref="{dist}"/></svg>')


def err(msg):
    sys.stderr.write(msg)
    sys.stderr.flush()


if "--digest" in args:
    fixture = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "digest.svg")
    data = open(fixture).read()
    if os.environ.get("FAKE_DIGEST") == "empty":
        data = '<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="1in" viewBox="0 0 1 1"></svg>'
    if os.environ.get("FAKE_DIGEST") == "slow":
        time.sleep(1.5)
    if os.environ.get("FAKE_DIGEST") == "fail":
        err("Unable to parse SVG.\n")
        sys.exit(1)
    with open(out_file, "w") as f:
        f.write(data)
    sys.exit(0)
if "--preview" in args:
    print("Estimated print time: 7.234 Seconds")
    sys.exit(0)
if mode in ("manual", "res_home"):
    sys.exit(0)

if behaviour == "slowstart":
    time.sleep(1)  # SIGINT here hits Python's default handler, like axicli still importing
    sys.exit(0)
if behaviour == "done":
    err(" 50%|##  \r 100%|####\n")
    write_output()
    sys.exit(0)
if behaviour == "slow":
    stop = []
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    for i in range(200):
        if stop:
            err("\nPlot paused by keyboard interrupt.\n")
            write_output()
            sys.exit(1)
        err(f"\r {i // 2}%|#")
        time.sleep(0.05)
    write_output()
    sys.exit(0)
if behaviour == "button":
    err("Plot paused by button press.\n")
    write_output()
    sys.exit(1)
if behaviour == "usb":
    err("Error: USB connection to AxiDraw lost.\n")
    write_output()
    sys.exit(1)
err("Failed to connect to AxiDraw.\n")
sys.exit(1)
