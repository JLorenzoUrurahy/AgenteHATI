---
name: "cli-anything-betaflight"
description: >-
  Configure Betaflight drone flight controllers (real FC on USB serial, or the SITL
  simulator) with cli-anything-betaflight. Read, find and set parameters (PIDs, rates,
  filters, motor protocol...), back up and restore configs, and stage changes offline
  with undo/redo, validate them against the firmware and apply them in one checked
  batch. Every command supports --json.
---

# cli-anything-betaflight

`cli-anything-betaflight` drives the firmware's own text CLI (`get`, `set`, `diff all`,
`batch`, `save`), so the firmware itself decides what is valid.

## Prerequisites

- The package is installed: `pip install -e <agent-harness>` (not on PyPI).
- One of these is reachable:
  - a real FC: `--port /dev/ttyACM0` (Linux), `COM3` (Windows). Betaflight Configurator
    must be closed.
  - SITL: `make TARGET=SITL` in the Betaflight source, with `BETAFLIGHT_SITL` pointing at
    `obj/main/betaflight_SITL.elf`. Then `cli-anything-betaflight sitl start`. The default
    port is `tcp://127.0.0.1:5761`.

## Global options (before the command)

| Option | Meaning |
|---|---|
| `--json` | JSON output. Errors: exit 1 with `{"ok": false, "error", "type"}` |
| `-p, --port` | serial device or `tcp://HOST:PORT` (env `BETAFLIGHT_PORT`) |
| `--project FILE` | project file for `project ...` commands |
| `--sitl-dir DIR` | workdir of the managed SITL (holds its `eeprom.bin`) |
| `--dry-run` | do not auto-save project edits |
| `--timeout S` | seconds to wait for the FC |

Scope options for `param get/set` and `project set/unset`: `--profile N` (PID profile),
`--rateprofile N`, `--battery-profile N`. Without one, profile parameters act on the
selected profile, and the reply's `scope` field says which.

## Command groups

### sitl: the simulator (real firmware, no drone)
| Command | Description |
|---|---|
| `sitl start [--fresh] [--binary PATH]` | start SITL; `--fresh` resets to factory defaults |
| `sitl status` / `sitl stop` | status, stop |

### fc: the flight controller
| Command | Description |
|---|---|
| `fc info` | firmware, MCU, config size, arming-disable flags, selected profiles |
| `fc save` | write EEPROM; **the FC reboots** |
| `fc discard` | reboot without saving (drops unsaved `param set`) |

### param: live parameters
| Command | Description |
|---|---|
| `param get NAME` | value, kind (range/lookup/string/array), min/max or allowed values, default |
| `param find PATTERN` | every parameter whose name contains PATTERN |
| `param set NAME VALUE [--save]` | set in RAM; `--save` also saves, reboots and verifies |

### backup: config scripts (same format as Configurator "Save to file")
| Command | Description |
|---|---|
| `backup pull -o FILE [--dump]` | `diff all` (or `dump all`) to FILE |
| `backup restore FILE [--no-save]` | apply line by line; saves only if **every** line was accepted |

### project: offline editing with undo/redo
| Command | Description |
|---|---|
| `project new -o FILE [--pull \| --from BACKUP]` | new project from the FC, a file, or empty |
| `project set NAME VALUE` / `project unset NAME` | stage or revert a change (auto-saved) |
| `project changes` / `show [--filter X]` / `info` / `history` | inspect |
| `project undo` / `redo` / `clear` | history (100 levels) |
| `project validate` | check names, ranges and lookup values on the connected FC (exit 1 on issues) |
| `project export -o FILE` | CLI script (base + changes) wrapped in `batch start/end` |
| `project apply [--no-save] [--skip-validate]` | validate → batch → save → reboot → verify → rebase |

## Agent workflow

```bash
B="cli-anything-betaflight --json"
$B fc info                                   # check connection and firmware first
$B param get gyro_lpf1_static_hz             # learn the range before you set
$B project new -o quad.json --pull           # snapshot the FC
$B --project quad.json project set p_roll 58 --profile 0
$B --project quad.json project set roll_rc_rate 120 --rateprofile 0
$B --project quad.json project validate      # fix issues; 'project undo' if needed
$B --project quad.json project apply         # → {"saved": true, "verified": true, "rebased": true}
```

Quick live change: `$B param set craft_name HATI --save`. It returns `old`, `new`, `saved`
and `verified`.

## Things to know

- **`save` reboots the FC.** The harness reconnects by itself: it restarts the SITL, or
  waits for the USB port to come back.
- A `param set` without `--save` lives only in RAM. Use `fc save` to keep it or
  `fc discard` to drop it.
- `backup restore` and `project apply` **never save a partly accepted config**. If any
  line is rejected, the FC reboots without saving, and the error lists each rejected line
  in `rejected: [{line, error}]`.
- `diff all` starts with `defaults nosave`, so restoring a diff resets everything else to
  defaults first. This matches Betaflight Configurator.
- Parameter names differ between firmware versions. Check with `param find` and
  `project validate` instead of assuming.
- Nothing here arms or flies the drone. On real hardware, take the props off before
  changing motor or ESC settings. SITL results are not flight tests.
