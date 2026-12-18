import tempfile
import unittest
from pathlib import Path

from axidraw_web.machine import usb_connected


class UsbConnectedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def device(self, name, vendor, product):
        d = self.root / name
        d.mkdir()
        (d / "idVendor").write_text(vendor + "\n")
        (d / "idProduct").write_text(product + "\n")

    def test_axidraw_plugged(self):
        self.device("1-1", "0424", "9512")
        self.device("1-1.2", "04d8", "fd92")
        self.assertIs(usb_connected(self.root), True)

    def test_axidraw_unplugged(self):
        self.device("1-1", "0424", "9512")
        (self.root / "1-0:1.0").mkdir()  # interfaces have no ids
        self.assertIs(usb_connected(self.root), False)

    def test_unknown_without_sysfs(self):
        self.assertIsNone(usb_connected(self.root / "missing"))


if __name__ == "__main__":
    unittest.main()
