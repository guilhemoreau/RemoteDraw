# Job control rework Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (user asked for inline work, no sub-agents). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Plotting never pays for the cut path, Cancel stops everything at any moment, and the carriage is only sent home when it has actually left home.

**Architecture:** The runner learns which mode the page is in (`view`: plot | cut) and only prepares the cut path in cut view. The knife build moves from an in-server thread to a low-priority child process that can be killed like any axicli child. Cancel works while plotting as well as paused; it reads the position axicli saved and skips the return home when the carriage never moved. Every command and its output is logged.

**Tech Stack:** Python 3.13 stdlib, axicli/pyaxidraw 3.9.6, unittest with tests/fake_axicli.py, vanilla JS page.

**Spec (from the user, 2026-12-16):**
1. When only plotting, no cut-path calculation runs.
2. Cancelling a plot stops everything (plot, estimates, cut-path work).
3. Cancel must never drive the carriage home when it has not moved (it hit the rail end when cancelled before any movement). The automatic return home is kept when the carriage has moved.
4. Speed everything up as much as possible (user, follow-up).
5. Observed: the cut path for "Strata V 03" (thousands of shapes) ran 2.5 h at ~75 % CPU on the Pi 1 and slowed the plot start; a plot showed no sign of life for ~5 min while axicli prepared the file.

## Global Constraints

- Pi 1 (ARMv6, one core, 426 MB): nothing heavy may run beside a plot; background work runs at `nice 10` and must be killable.
- Black and white UI, minimal copy; no new tabs.
- Never send a motion command whose start position is uncertain.
- All 104 existing tests keep passing; run with `python3 -m unittest discover -s tests`.

## Review Focus

1. Cancel pressed while axicli is still loading (no resume file yet) → no motion, state `ready`.
2. Cancel pressed mid-plot → pause, then exactly one return home.
3. Switching Plot → Cut → Plot quickly → at most one cut build running; it is killed on the way back.
4. Server restart while in cut view with no cut path → rebuild starts; in plot view → it does not.
5. Huge file (5 000 closed shapes) → knife build finishes in seconds locally, not hours.

---

### Task 1: Command log

**Files:** Modify `axidraw_web/runner.py`, `axidraw_web/machine.py` (callers only). Test `tests/test_runner.py`.

**Produces:** `Runner._log(kind: str, text: str) -> None`; file `<data>/commands.log`, trimmed to its last 200 kB when it passes 400 kB.

- [ ] Test `test_commands_are_logged`: upload, plot (fake "done"), then `commands.log` contains the plot's argv (`--progress`) and the fake's output (`100%`), and the manual `pen_up` line.
- [ ] Run, expect FAIL (no file).
- [ ] Implement: `_spawn` logs `"$ " + argv`; `_read` logs the collected output and `exit=<code>`; `_run_in_process` logs label, options, result. Also print one line per command to stdout so it reaches `journalctl -u axidraw-web`.
- [ ] Run suite, PASS. Commit `feat: log every AxiDraw command and its output`.

### Task 2: Cut path only in Cut view

**Files:** Modify `axidraw_web/runner.py`, `axidraw_web/server.py`, `axidraw_web/static/index.html`. Test `tests/test_runner.py`, `tests/test_server.py`.

**Produces:** persisted state key `view` ("plot" default); `Runner.set_view(view: str) -> None` (ValueError on other values); route `PUT /api/view {"view": "plot"|"cut"}`.

Behaviour:
- `_prepare(full)` always queues the plot estimate when `full`; queues digest → build → cut estimate only when `view == "cut"`.
- `set_view("cut")` when idle and the cut path is not ready → start the cut steps. `set_view("plot")` → `_stop_background()` for cut steps (plot estimate is kept if it is the one running).
- `recover()` and `_after_task()` follow the same rule.
- Page: selecting the Plot or Cut tab calls `PUT /api/view`; Advanced does not change it. On load the page sends its tab.

- [ ] Tests: `test_plot_view_never_digests` (upload in plot view → no `--digest` call, `cut_ready` false, `background` false after the estimate); `test_cut_view_builds_cut_path` (set_view cut → digest and cut estimate run, `cut_ready` true); `test_back_to_plot_stops_cut_work` (FAKE_DIGEST slow: set_view cut, then plot → digest child killed, `background` false); server test for `PUT /api/view` 200 and 400 on `"x"`.
- [ ] Run, expect FAIL. Implement. Run suite, PASS.
- [ ] Adjust existing tests that assume a cut path after upload: call `set_view("cut")` first in their setup helper (`ready()` gains `view="cut"` parameter where needed).
- [ ] Commit `feat: prepare the cut path only in Cut view`.

### Task 3: Fast, killable knife build

**Files:** Create `axidraw_web/knife_job.py`. Modify `axidraw_web/knife.py`, `axidraw_web/runner.py`. Test `tests/test_knife.py`, `tests/test_runner.py`.

**Produces:** `python -m axidraw_web.knife_job DIGEST SETTINGS_JSON OUT_DIR` writing `cut.svg`, `cut-preview.svg` and printing one JSON line `{"stats": {...}}` or exit 1 with the message on stderr. The runner spawns it with `nice -n 10` through the same `_spawn` path as axicli (kind "background"), so `_stop_background()` kills it.

Speed:
- `classify`: precompute each closed polygon's bounding box and area; test `_inside` only when the probe lies in the box and the other polygon is larger.
- `order`: nearest neighbour over a coarse grid (10 mm cells) instead of scanning every remaining item.

- [ ] Test `test_classify_many_shapes_is_fast`: 5 000 1 mm squares in a grid plus 50 frames around groups → `classify` + `order` under 3 s on the Mac; kinds/depths equal to the brute-force result on a 200-shape sample.
- [ ] Test `test_knife_job_cli`: run the module on `tests/fixtures/digest.svg` → files written, stats `{"shapes": 1, "holes": 1, "lines": 1}`.
- [ ] Test `test_cut_build_is_killed_by_plot`: with a slow build (env `KNIFE_JOB_SLEEP` honoured by knife_job for tests), start plot → build child gone, cut files not written.
- [ ] Run, expect FAIL. Implement. Run suite, PASS.
- [ ] Commit `perf: knife build as a low-priority child process, bounding-box nesting test`.

### Task 3b: Plot from a prepared Plob

Measured on the Pi (under load): axicli needs 56 s to prepare the Strata SVG, 21 s from its Plob, 15 s bare start-up.

**Files:** Modify `axidraw_web/runner.py`, `tests/fake_axicli.py`. Test `tests/test_runner.py`.

**Produces:** `digest.svg` (already made with `--digest 2 --model N [--no_rotate]`, now also `--reordering R`) is made first for every upload in both views; the plot estimate and the plot itself read `digest.svg` instead of `current.svg`. Settings that change the Plob (`model`, `auto_rotate`, `reordering`) make it stale (full rebuild); others do not. If the digest fails, plot falls back to `current.svg`.

- [ ] Tests: `test_plot_reads_plob` (plot argv[0] ends with `digest.svg`); `test_estimate_reads_plob`; `test_plob_rebuilt_on_model_change`, `test_plob_kept_on_speed_change` (no new `--digest` call); `test_plot_falls_back_without_plob` (FAKE_DIGEST fail → plot uses current.svg).
- [ ] Run, FAIL. Implement. PASS. Commit `perf: plot and estimate from a prepared Plob`.
- Order of background steps becomes: digest → plot estimate → (cut view) build → cut estimate.

### Task 4: Cancel stops everything, home only if moved

**Files:** Modify `axidraw_web/parse.py`, `axidraw_web/runner.py`, `axidraw_web/static/index.html`, `tests/fake_axicli.py`. Test `tests/test_parse.py`, `tests/test_runner.py`.

**Produces:** `parse.resume_moved(svg_bytes) -> bool` — true when the `plotdata` element has `last_x` or `last_y` > 0.01 (mm) or `pause_dist` > 0; false when missing/unreadable. `Runner.cancel()` accepted in `plotting` and `paused`.

Behaviour:
- Cancel while plotting: stop background work, set `cancel_requested`, SIGINT the plot child. On exit, if a resume file exists and `resume_moved` → run `res_home` (existing path); otherwise → state `ready`, progress cleared, no command sent.
- Cancel while paused: same `resume_moved` check before `res_home`.
- A SIGINT during axicli start-up (no resume file) ends in `ready`, never `paused`.
- Page: Cancel button visible while plotting, next to Pause.

- [ ] Fake axicli: write `<plotdata last_x=".." last_y=".." pause_dist=".."/>` in its output file; env `FAKE_POS` (default `"12.5,3.0,1000"`, `"0,0,0"` for not moved).
- [ ] Tests: `test_resume_moved` (moved, at origin, missing plotdata, garbage); `test_cancel_while_plotting_returns_home` (slow fake → cancel → one `res_home` call → `ready`); `test_cancel_before_motion_sends_nothing` (FAKE_POS 0,0,0 → no `res_home`, `ready`); `test_cancel_during_startup` (slowstart → no `res_home`, `ready`); `test_cancel_paused_at_origin_skips_home`.
- [ ] Run, expect FAIL. Implement. Run suite, PASS.
- [ ] Commit `fix: cancel any time; return home only when the carriage moved`.

### Task 5: Show that the plot is being prepared

**Files:** Modify `axidraw_web/runner.py`, `axidraw_web/static/index.html`. Test `tests/test_runner.py`.

- `_start_job` sets `progress` to `None`; the first progress line sets a number.
- Page: while plotting with `progress == null`, status reads "Preparing file…" and the bar is empty.

- [ ] Test `test_progress_unknown_until_axicli_reports`: slowstart fake → state plotting with progress None.
- [ ] Run, FAIL. Implement. PASS. Commit `feat: show preparing state before the first move`.

### Task 6: Deploy and verify on the Pi

- [ ] `python3 -m unittest discover -s tests` → all pass. `./deploy/deploy.sh`.
- [ ] Time from Plot click to first movement for the Strata file; target under 30 s (was ~5 min).
- [ ] Upload the Strata file in Plot view: only "Estimating", then idle; `top` shows the server below 5 % CPU.
- [ ] Open Cut tab: cut path builds in minutes, not hours; back to Plot mid-build → `pgrep -f knife_job` empty.
- [ ] Plot, cancel during "Preparing file…" → no movement, state ready; `commands.log` shows no `res_home`. (User present at the machine.)
- [ ] Plot, let it draw a few seconds, Cancel → pen up, single return home.
- [ ] Update memory note; commit.
