# AxiDraw Pi — Web UI Design

Date: 2026-12-09
Status: draft, awaiting approval

## Intent

A web page served by the Raspberry Pi 1 (`axidraw.local`) that drives the AxiDraw.
One user (the owner). Files arrive already prepared, so the page only has to
send them, control the plot, and expose the plotter's settings.

Design language: Dieter Rams, "less, but better". Black and white only.
Every element has a job; nothing is decorative.

## Goals

- Upload one SVG, see a preview, plot it.
- Pause, resume and cancel a plot; pausing never loses the plot's position.
- The plot's state survives closing the tab, reloading the page and restarting the server.
- Basic settings on the main screen; advanced settings in their own tab.
- Settings persist on the Pi.
- Pen up/down, motors off and home controls, for setup and pen-height tuning.

## Non-goals

- Queue, history, multiple users, accounts, login.
- Editing, scaling or fitting SVGs (files are prepared beforehand).
- Layers mode, multiple plotters, webhooks.
- HTTPS. The page is LAN-only; anyone on the LAN can use it (accepted).

## Anti-goals (failure even if it works)

- Colour, gradients, shadows, rounded corners, icons used as decoration.
- Advanced settings crowding the main screen.
- A plot lost or restarted from zero because of a reload or a pause.
- Anything heavy enough to make the Pi 1 sluggish.

## Constraints

- Raspberry Pi 1: single-core 700 MHz ARMv6, 426 MB RAM, Python 3.13.
- AxiDraw software installed: `axicli` 3.9.6 in `/home/pi/axidraw-venv`.
- No new dependencies. No build step, no JS/CSS libraries.

## Approaches

1. **Python standard-library HTTP server + `axicli` subprocess per job (picked).**
   Zero dependencies. The plot runs in its own process, so pause is a signal to
   that process and a crash can't take the page down.
2. Same server, driving the `pyaxidraw` Python API in-process. Finer progress,
   but in-process software pause is fragile and a crash kills the server.
3. Flask (or similar). Nicer routing, but extra dependencies and RAM for one page.

The owner picked 1.

## Architecture

```
browser ── HTTP ──> server.py (stdlib ThreadingHTTPServer, systemd service)
                       │
                       ├── state.json / settings.json   (~/axidraw-data/)
                       └── spawns: axicli <file> [settings] -o resume.svg
                                         │
                                         └── USB → AxiDraw
```

- Code: `/home/pi/axidraw-server/` (`server.py`, `index.html`).
  Source of truth on the Mac at `~/axidraw-server/`, deployed with `scp`/`rsync`.
- Data: `/home/pi/axidraw-data/`: `current.svg`, `resume.svg`, `settings.json`, `state.json`.
- Service: systemd unit `axidraw-web.service`, runs as `pi`, restarts on failure,
  listens on port 80 via `AmbientCapabilities=CAP_NET_BIND_SERVICE`,
  so the page is at `http://axidraw.local/`.

### Plot lifecycle

States: `empty` → `ready` → `plotting` → `paused` / `done` / `error`.

| Action | What the server does |
|---|---|
| Upload | Only when not plotting. Saves `current.svg`, clears `resume.svg`, state `ready`. Starts a background time estimate (`axicli --preview -T`). |
| Plot | `axicli current.svg <settings> -o resume.svg` |
| Pause | Sends SIGINT to the `axicli` process; axicli stops and writes progress into `resume.svg`. State `paused`. |
| Resume | `axicli resume.svg --mode res_plot <settings> -o resume.svg` |
| Cancel (when paused) | `axicli resume.svg --mode res_home`; carriage returns home; state `ready`. |
| Physical pause button | axicli exits with progress saved; server treats it as `paused`. |
| Server restart mid-plot | On start, if state was `plotting`, it becomes `paused` when `resume.svg` holds progress, else `error`. |

`done` vs `paused` after the process exits: decided from axicli's exit status and
output/resume data. The builder confirms the exact signal on the device.

Progress: parsed from axicli's progress output (`--progress`) when possible;
elapsed time always shown. If parsing proves unreliable, show elapsed and estimate only.

### HTTP API (JSON)

```
GET  /                 index.html
GET  /api/state        {state, filename, width, height, estimate, elapsed, progress, error}
GET  /api/file         current.svg (for preview)
POST /api/upload       raw SVG body, filename in header; max 20 MB
POST /api/plot | /api/pause | /api/resume | /api/cancel
GET  /api/settings     PUT /api/settings
POST /api/manual       {cmd: pen_up | pen_down | motors_off | home}
```

The page polls `/api/state` every 2 s while plotting, 10 s otherwise.

Manual commands are refused while plotting.

## Settings

Stored in `settings.json`; each maps directly to an `axicli` option.
Defaults = axicli defaults.

**Basic (main screen)**
- Drawing speed: `speed_pendown` 1–100
- Travel speed: `speed_penup` 1–100
- Acceleration: `accel` 1–100
- Model: `model` 1–7, by name (A4, A3, XLX, MiniKit, SE/A1, SE/A2, B6)
- Copies: `copies` (0 = continuous) and delay between copies `page_delay`

**Advanced tab**
- Pen height up / down: `pen_pos_up`, `pen_pos_down` 0–100, each with a
  "Test" button that moves the pen to that height
- Pen raise / lower rate: `pen_rate_raise`, `pen_rate_lower` 1–100
- Delay after pen up / down: `pen_delay_up`, `pen_delay_down` (ms)
- Constant speed: `const_speed` on/off
- Path ordering: `reordering` 0, 1, 2, 4 (by name)
- Auto-rotate: inverse of `no_rotate`
- Servo type: `penlift` 1–3
- Reset to defaults

Settings changes apply to the next plot or resume, not to a running plot.

## Interface

One page, two tabs: **Plot** and **Advanced**.

```
AxiDraw                                         Ready
────────────────────────────────────────────────────────
 Plot   Advanced
────────────────────────────────────────────────────────
┌──────────────────────┐   drawing.svg
│                      │   210 × 297 mm
│       preview        │   About 42 min
│                      │
└──────────────────────┘   [ Replace file ]

[ Plot ]   Pause   Cancel
━━━━━━━━━━━━━━━━━━━━━━━━━━━━──────────── 64 %   27:10

────────────────────────────────────────────────────────
Drawing speed     ─────●──────────   25
Travel speed      ──────────●─────   75
Acceleration      ───────●────────   75
Model             A4 ▾
Copies            1

Pen   Up  Down      Motors off      Home
```

- With no file: the preview area becomes the drop zone ("Drop SVG or choose file").
- Only the actions that are possible right now are shown or enabled.
- Status is a word, top right: Ready, Plotting, Paused, Done, Error.

### Visual rules

- `#000` on `#fff`. No other colours.
- Disabled = 30% opacity of black (the only in-between tone). Builder's call; flag if it reads as grey.
- System sans-serif (`-apple-system, Helvetica, Arial`); two sizes, two weights.
- 1 px black rules for structure. Primary button solid black with white text;
  secondary buttons text only or 1 px outline. No rounded corners, shadows or animation,
  except the progress bar filling.
- Generous whitespace, left-aligned, one column, max width ~720 px; works on a phone.
- Single `index.html` with inline CSS and JS. Under ~30 KB.

## Left to the builder

- Exact detection of done vs paused, and progress parsing (verify on device).
- Reading SVG width/height (mm/in/px) for the size line.
- Error messages: one plain sentence, from axicli's last output line.
- Slider vs number input details, as long as the values are exact and editable.
