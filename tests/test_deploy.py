import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "deploy.sh"


class DeployTest(unittest.TestCase):
    """deploy.sh with stand-ins for rsync and ssh, so nothing leaves this machine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "log"
        for tool in ("rsync", "ssh"):
            f = Path(self.tmp.name) / tool
            f.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{self.log}"\ncase "$*" in *broken*) exit 1;; esac\n')
            f.chmod(0o755)

    def deploy(self, *names):
        env = {**os.environ, "PATH": self.tmp.name + os.pathsep + os.environ["PATH"]}
        p = subprocess.run(["sh", str(SCRIPT), *names], env=env, stdin=subprocess.DEVNULL, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = self.log.read_text() if self.log.exists() else ""
        return p.returncode, p.stdout, log

    def test_default_name(self):
        code, out, log = self.deploy()
        self.assertEqual(code, 0)
        self.assertIn("pi@axidraw.local:axidraw-server/", log)
        self.assertIn("http://axidraw.local/", out)

    def test_several_names(self):
        code, out, log = self.deploy("left", "right")
        self.assertEqual(code, 0)
        self.assertIn("pi@left.local:", log)
        self.assertIn("pi@right.local:", log)
        self.assertNotIn("axidraw.local", log)

    def test_one_failure_does_not_stop_the_others(self):
        code, out, log = self.deploy("broken", "right")
        self.assertEqual(code, 1)
        self.assertIn("Failed: broken", out)
        self.assertIn("http://right.local/", out)

    def test_bad_names_refused_before_anything_is_sent(self):
        for name in ("My Plotter", "-x", "a;b", "under_score", "two\nlines", ""):
            code, out, log = self.deploy("good", name)
            self.assertEqual((code, log), (2, ""), name)


if __name__ == "__main__":
    unittest.main()
