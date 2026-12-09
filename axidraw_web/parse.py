"""Pure helpers: SVG size, axicli output parsing, exit classification."""
import re
import xml.etree.ElementTree as ET

_UNITS_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "": 25.4 / 96}
_LENGTH = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*([a-z]*)\s*$", re.I)
_PROGRESS = re.compile(r"(\d{1,3})%\|")
_ESTIMATE = re.compile(r"Estimated print time:\s*([^\n]+)")


def _root(data: bytes):
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return None
    return root if root.tag in ("svg", "{http://www.w3.org/2000/svg}svg") else None


def is_svg(data: bytes) -> bool:
    return bool(data) and _root(data) is not None


def _length_mm(value):
    m = _LENGTH.match(value or "")
    if not m or m.group(2).lower() not in _UNITS_MM:
        return None
    return float(m.group(1)) * _UNITS_MM[m.group(2).lower()]


def svg_size_mm(data: bytes):
    root = _root(data)
    if root is None:
        return None
    w, h = _length_mm(root.get("width")), _length_mm(root.get("height"))
    if w and h:
        return (w, h)
    parts = (root.get("viewBox") or "").replace(",", " ").split()
    if len(parts) == 4:
        try:
            vw, vh = float(parts[2]), float(parts[3])
        except ValueError:
            return None
        return (vw * 25.4 / 96, vh * 25.4 / 96)
    return None


def parse_estimate(output: str):
    m = _ESTIMATE.search(output)
    if not m:
        return None
    text = m.group(1).strip()
    clock = re.match(r"(\d+(?::\d{1,2}){1,2})\b", text)
    if clock:
        total = 0
        for part in clock.group(1).split(":"):
            total = total * 60 + int(part)
        return total
    num = re.match(r"([0-9]*\.?[0-9]+)\s*Seconds", text, re.I)
    return float(num.group(1)) if num else None


def parse_progress(chunk: str):
    found = _PROGRESS.findall(chunk)
    return int(found[-1]) if found else None


def classify_exit(code: int, output: str):
    if code == 0:
        return ("done", "")
    if "USB connection to AxiDraw lost" in output:
        return ("paused", "USB connection to AxiDraw lost.")
    if "Plot paused" in output:
        return ("paused", "")
    lines = [l.strip() for l in re.split(r"[\r\n]+", output) if l.strip() and "%|" not in l]
    return ("error", lines[-1] if lines else "Plot failed.")
