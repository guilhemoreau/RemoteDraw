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


def _viewbox_unit_mm(data: bytes) -> float:
    """mm per viewBox unit when no width/height is given.
    Illustrator writes points (72/in); the SVG default, used by Inkscape and others, is px (96/in)."""
    if b"data-name=" in data or b"Adobe Illustrator" in data:
        return 25.4 / 72
    return 25.4 / 96


def _viewbox(root):
    parts = (root.get("viewBox") or "").replace(",", " ").split()
    if len(parts) != 4:
        return None
    try:
        return float(parts[2]), float(parts[3])
    except ValueError:
        return None


def svg_size_mm(data: bytes):
    root = _root(data)
    if root is None:
        return None
    w, h = _length_mm(root.get("width")), _length_mm(root.get("height"))
    if w and h:
        return (w, h)
    vb = _viewbox(root)
    if not vb:
        return None
    unit = _viewbox_unit_mm(data)
    return (vb[0] * unit, vb[1] * unit)


_SVG_TAG = re.compile(rb"<svg\b[^>]*>", re.S)
_SIZE_ATTR = re.compile(rb'\s(?:width|height)\s*=\s*("[^"]*"|\'[^\']*\')')


def with_size(data: bytes) -> bytes:
    """Give a file without a usable width/height explicit mm dimensions from its viewBox.
    The AxiDraw software refuses files without a page size."""
    root = _root(data)
    if root is None or (_length_mm(root.get("width")) and _length_mm(root.get("height"))):
        return data
    size = svg_size_mm(data)
    m = _SVG_TAG.search(data)
    if not size or not m:
        return data
    tag = _SIZE_ATTR.sub(b"", m.group(0))
    end = len(tag) - (2 if tag.endswith(b"/>") else 1)
    tag = tag[:end] + f' width="{size[0]:.3f}mm" height="{size[1]:.3f}mm"'.encode() + tag[end:]
    return data[:m.start()] + tag + data[m.end():]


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


def resume_moved(data: bytes) -> bool:
    """True when an axicli output file says the carriage left Home (plotdata last_x/last_y in mm,
    pause_dist in µm). Missing or unreadable data counts as not moved: never send a move blind."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return False
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == "plotdata":
            try:
                x, y = abs(float(el.get("last_x", 0))), abs(float(el.get("last_y", 0)))
                dist = float(el.get("pause_dist", 0))
            except ValueError:
                return False
            return x > 0.01 or y > 0.01 or dist > 0
    return False


# axicli prints these and still exits 0
_REFUSED = {"does not have valid dimensions": "This file has no page size. Set its width and height in mm."}


def classify_exit(code: int, output: str):
    for needle, message in _REFUSED.items():
        if needle in output:
            return ("error", message)
    if code == 0:
        return ("done", "")
    if "USB connection to AxiDraw lost" in output:
        return ("paused", "USB connection to AxiDraw lost.")
    if "Plot paused" in output:
        return ("paused", "")
    lines = [l.strip() for l in re.split(r"[\r\n]+", output) if l.strip() and "%|" not in l]
    return ("error", lines[-1] if lines else "Plot failed.")
