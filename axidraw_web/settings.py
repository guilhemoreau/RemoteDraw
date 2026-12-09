"""Plotter settings: defaults, validation, mapping to axicli options, persistence."""
import json
import os
from pathlib import Path

# key: (kind, allowed, default). kind "int" uses (min, max) or a tuple of values; "bool" flags.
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
    "auto_rotate": ("bool", None, True),
    "penlift": ("int", (1, 3), 1),
}

DEFAULTS = {k: v[2] for k, v in SPEC.items()}
BASIC_KEYS = ("speed_pendown", "speed_penup", "accel", "model", "copies", "page_delay")
ADVANCED_KEYS = tuple(k for k in SPEC if k not in BASIC_KEYS)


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
        else:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key}: must be a whole number")
            if kind == "choice" and value not in allowed:
                raise ValueError(f"{key}: must be one of {', '.join(map(str, allowed))}")
            if kind == "int" and not allowed[0] <= value <= allowed[1]:
                raise ValueError(f"{key}: must be between {allowed[0]} and {allowed[1]}")
        out[key] = value
    return out


def to_args(s: dict) -> list:
    args = []
    for key, (kind, _, _) in SPEC.items():
        if key == "const_speed":
            if s[key]:
                args.append("--const_speed")
        elif key == "auto_rotate":
            if not s[key]:
                args.append("--no_rotate")
        else:
            args += [f"--{key}", str(s[key])]
    return args


def load(path: Path) -> dict:
    try:
        return validate(json.loads(Path(path).read_text()))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(path: Path, s: dict) -> None:
    write_json_atomic(path, s)


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)
