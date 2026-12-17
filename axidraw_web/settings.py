"""Plotter settings: defaults, validation, mapping to axicli options, persistence."""
import json
import os
from pathlib import Path

# key: (kind, allowed, default). "int"/"float": (min, max); "choice": allowed values; "bool": flag.
# Keys starting with "cut_" or "blade_" belong to cut mode and are never passed to axicli directly.
SPEC = {
    "speed_pendown": ("int", (1, 100), 25),
    "speed_penup": ("int", (1, 100), 75),
    "accel": ("int", (1, 100), 75),
    "model": ("int", (1, 7), 1),
    "copies": ("int", (0, 999), 1),
    "page_delay": ("int", (0, 3600), 15),
    "pen_pos_up": ("int", (0, 100), 60),
    "pen_pos_down": ("int", (0, 100), 30),
    "pen_rate_raise": ("int", (1, 100), 75),
    "pen_rate_lower": ("int", (1, 100), 50),
    "pen_delay_up": ("int", (0, 5000), 0),
    "pen_delay_down": ("int", (0, 5000), 0),
    "const_speed": ("bool", None, False),
    "reordering": ("choice", (0, 1, 2, 4), 0),
    "orientation": ("choice", ("auto", "none", "right", "flip", "left"), "auto"),
    "penlift": ("int", (1, 3), 1),
    "cut_type": ("choice", ("auto", "shapes", "holes"), "auto"),
    "cut_passes": ("int", (1, 10), 1),
    "cut_speed": ("int", (1, 100), 15),
    "cut_depth": ("int", (0, 100), 20),
    "blade_offset": ("float", (0, 2), 0.25),
    "cut_overlap": ("float", (0, 20), 2),
}

DEFAULTS = {k: v[2] for k, v in SPEC.items()}
BASIC_KEYS = ("speed_pendown", "speed_penup", "accel", "copies", "page_delay")
CUT_KEYS = ("cut_type", "cut_passes", "cut_speed", "cut_depth")
ADVANCED_KEYS = tuple(k for k in SPEC if k not in BASIC_KEYS + CUT_KEYS)
CUT_ONLY = ("cut_type", "cut_passes", "cut_speed", "cut_depth", "blade_offset", "cut_overlap")
# clockwise degrees for each fixed orientation; "auto" turns portrait pages counter-clockwise, as axicli does
TURNS = {"none": 0, "right": 90, "flip": 180, "left": 270}


def rotation(s: dict, width_mm, height_mm) -> int:
    """Clockwise degrees the page is turned before plotting."""
    if s["orientation"] == "auto":
        return 270 if (width_mm and height_mm and height_mm > width_mm) else 0
    return TURNS[s["orientation"]]


def validate(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("settings: expected an object")
    out = dict(DEFAULTS)
    for key, value in data.items():
        if key not in SPEC:
            raise ValueError(f"{key}: unknown setting")
        kind, allowed, _ = SPEC[key]
        if kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{key}: must be true or false")
        elif kind == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key}: must be a number")
            if not allowed[0] <= value <= allowed[1]:
                raise ValueError(f"{key}: must be between {allowed[0]} and {allowed[1]}")
        elif kind == "choice" and isinstance(allowed[0], str):
            if value not in allowed:
                raise ValueError(f"{key}: must be one of {', '.join(allowed)}")
        else:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key}: must be a whole number")
            if kind == "choice" and value not in allowed:
                raise ValueError(f"{key}: must be one of {', '.join(map(str, allowed))}")
            if kind == "int" and not allowed[0] <= value <= allowed[1]:
                raise ValueError(f"{key}: must be between {allowed[0]} and {allowed[1]}")
        out[key] = value
    return out


def to_options(s: dict, mode: str = "plot") -> dict:
    """AxiDraw option values. Cut mode: cut speed and knife depth, one copy, path order kept as built."""
    if mode == "cut":
        s = {**s, "speed_pendown": s["cut_speed"], "pen_pos_down": s["cut_depth"], "copies": 1, "reordering": 4}
    out = {k: s[k] for k in SPEC if k not in CUT_ONLY and k != "orientation"}
    # only "auto" leaves the turn to axicli; fixed orientations are applied to the file by the server
    out["auto_rotate"] = s["orientation"] == "auto"
    return out


def to_args(s: dict, mode: str = "plot") -> list:
    """axicli command-line options for the same values as to_options."""
    args = []
    for key, value in to_options(s, mode).items():
        if key == "const_speed":
            if value:
                args.append("--const_speed")
        elif key == "auto_rotate":
            if not value:
                args.append("--no_rotate")
        else:
            args += [f"--{key}", str(value)]
    return args


def load(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text())
        if isinstance(data, dict) and "auto_rotate" in data:  # settings saved before orientation existed
            data["orientation"] = "auto" if data.pop("auto_rotate") else "none"
        return validate(data)
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(path: Path, s: dict) -> None:
    write_json_atomic(path, s)


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)
