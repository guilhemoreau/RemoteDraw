"""Build the cut path in its own process, so the server can kill it and run it at low priority.

    python -m axidraw_web.knife_job DIGEST SETTINGS_JSON OUT_DIR

Writes OUT_DIR/cut.svg and OUT_DIR/cut-preview.svg (atomically), prints {"stats": {...}} as its
last line. On failure: exit 1, the message on stderr.
"""
import json
import os
import sys
from pathlib import Path

from . import knife


def main(argv):
    digest, settings, out = Path(argv[0]), Path(argv[1]), Path(argv[2])
    if os.environ.get("KNIFE_JOB_SLEEP"):  # tests: a build long enough to be interrupted
        import time
        time.sleep(float(os.environ["KNIFE_JOB_SLEEP"]))
    try:
        data, stats, preview = knife.build(digest.read_bytes(), json.loads(settings.read_text()))
    except (OSError, ValueError) as e:
        sys.stderr.write(f"{e}\n")
        return 1
    for name, content in (("cut-preview.svg", preview), ("cut.svg", data)):
        tmp = out / (name + ".tmp")
        tmp.write_bytes(content)
        os.replace(tmp, out / name)
    print(json.dumps({"stats": stats}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
