# cli-anything-betaflight

`cli-anything-betaflight` configures Betaflight flight controllers from the command line,
and is meant for AI agents as much as for people. Every read and write is typed into the
firmware's own CLI, so the firmware decides what is valid. It works with:

- a real flight controller on USB serial (`--port /dev/ttyACM0`, or `COM3` on Windows)
- the Betaflight SITL build (the real firmware compiled for Linux), for testing with no drone

Every command accepts `--json`. Running the command with no arguments opens an
interactive REPL.

## Install

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # from agent-harness/
cli-anything-betaflight --help
```

Dependencies: Python 3.10+, `click`, `prompt-toolkit`, and `pyserial` for real FCs.

### The Betaflight dependency

The firmware itself is what answers every command. Choose one:

- **Real FC:** plug it in over USB and close Betaflight Configurator, which holds the port.
  On Linux, add yourself to the `dialout` group.
- **SITL (no hardware):** build it once:
  ```bash
  git clone https://github.com/betaflight/betaflight && cd betaflight
  make TARGET=SITL            # → obj/main/betaflight_SITL.elf
  export BETAFLIGHT_SITL=$PWD/obj/main/betaflight_SITL.elf
  ```

## Usage

```bash
# Simulator
cli-anything-betaflight sitl start --fresh          # CLI on tcp://127.0.0.1:5761
cli-anything-betaflight fc info

# Real FC
cli-anything-betaflight -p /dev/ttyACM0 fc info
```

### Live parameters

```bash
cli-anything-betaflight param get gyro_lpf1_static_hz      # value, range, default
cli-anything-betaflight param find dshot                   # every name containing "dshot"
cli-anything-betaflight param get p_roll --profile 1       # PID profile 1
cli-anything-betaflight param set motor_pwm_protocol DSHOT600          # RAM only
cli-anything-betaflight fc save                            # write EEPROM (FC reboots)
cli-anything-betaflight fc discard                         # reboot, drop unsaved changes
cli-anything-betaflight param set craft_name HATI --save   # set + save + verify
```

### Backups (the same files Betaflight Configurator uses)

```bash
cli-anything-betaflight backup pull -o quad.txt            # 'diff all'
cli-anything-betaflight backup pull -o full.txt --dump     # 'dump all'
cli-anything-betaflight backup restore quad.txt            # apply + save + verify
```

`restore` sends the lines one at a time. If the FC rejects any line, it reboots without
saving and prints every rejected line. A half-applied config is never kept.

### Offline config projects (undo/redo, validate, apply)

```bash
P="--project quad.json"
cli-anything-betaflight project new -o quad.json --pull    # or --from backup.txt
cli-anything-betaflight $P project set p_roll 58 --profile 0
cli-anything-betaflight $P project set roll_rc_rate 120 --rateprofile 0
cli-anything-betaflight $P project changes
cli-anything-betaflight $P project validate                # checks names, ranges, values on the FC
cli-anything-betaflight $P project undo
cli-anything-betaflight $P project export -o quad-new.txt  # script to paste anywhere
cli-anything-betaflight $P project apply                   # batch → save → verify → rebase
```

Project edits are saved automatically after each command. Pass `--dry-run` to try a
change without writing the project file.

### JSON for agents

```bash
cli-anything-betaflight --json param get vbat_scale
# {"name": "vbat_scale", "value": "110", "kind": "range", "min": 0.0, "max": 255.0, ...}
```

On failure the exit code is 1 and the output is `{"ok": false, "error": "...", "type": "..."}`.
Lines the FC rejected are listed under `"rejected"`.

## Safety

These commands only change configuration. None of them arm the motors or fly. Still, take
the props off when you change motor protocol, mixer or ESC settings on a real quad.
Simulator results are not flight tests.

## Tests

```bash
pip install -e '.[test]'
export BETAFLIGHT_SITL=/path/to/betaflight_SITL.elf     # TCP 5761 must be free
CLI_ANYTHING_FORCE_INSTALLED=1 python -m pytest cli_anything/betaflight/tests -v -s
```

The E2E tests run against the real SITL firmware and fail, rather than skip, if it is
missing. `tests/TEST.md` has the plan and the latest results.
