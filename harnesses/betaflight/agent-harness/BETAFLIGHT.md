# Betaflight: analysis and SOP for the harness

Source analysed: https://github.com/betaflight/betaflight at 43be03a (firmware 2027.6.0,
MSP API 1.49).

## Backend engine

Betaflight is flight-controller firmware written in C. The two GUIs people use, Betaflight
Configurator and the App, are clients of two interfaces the firmware itself provides:

| Interface | Code | Used by the harness |
|---|---|---|
| Text CLI (`#` on a serial port) | `src/main/cli/cli.c`, settings table `src/main/cli/settings.c` | **yes, for everything** |
| MSP binary protocol | `src/main/msp/` | no, the CLI covers parameter configuration |

The settings table is the parameter registry: each entry has a name, a type (range, lookup
table, string or array), bounds, and a parameter group (PG). The CLI exposes it as:

- `get <pattern>` prints value, `Allowed range:` / `Allowed values:` / `String length:`,
  and `Default value:` when the value differs from the default. For profile parameters it
  also prints the `profile N` line.
- `set name = value` reports `###ERROR IN set: INVALID VALUE###` or `INVALID NAME`.
- `diff all` / `dump all` produce a full config script. It starts with `defaults nosave`
  and walks through `profile N`, `rateprofile N` and `battery_profile N` sections, then
  restores the original selection.
- `batch start` … `batch end` makes the firmware print `ERRORS WERE DETECTED` at the end.
- `save` writes the EEPROM and **reboots**. `exit` reboots **without** saving.

## Mapping GUI actions to the CLI

| Configurator action | CLI | Harness command |
|---|---|---|
| Edit a field + "Save" | `set` … `save` | `param set … --save` |
| PID tab, profile dropdown | `profile N` | `--profile N` |
| Rateprofile dropdown | `rateprofile N` | `--rateprofile N` |
| Presets / CLI paste | script lines in a batch | `project apply`, `backup restore` |
| "Save to file" (CLI tab) | `diff all` | `backup pull` |
| Setup tab info | `version`, `status` | `fc info` |

## Data model

The native format is the CLI script. The harness keeps it verbatim and models only the
`set` lines, per scope (`master`, `profile N`, `rateprofile N`, `battery_profile N`). Lines
the harness does not interpret (feature, serial, aux, resource, map, …) pass through
unchanged. A project is JSON holding the base script plus pending changes, with an undo and
redo stack.

## Findings that shaped the design (checked on SITL)

1. **The firmware saves even after batch errors.** `batch end` warns, but a following `save`
   still writes. The harness therefore never sends `save` after a rejected line. It sends
   `exit` (reboot without saving) instead.
2. **`save` reboots.** On SITL the process exits (`[system]Reset!`), so the harness restarts
   it in the same workdir, where `eeprom.bin` lives. On USB it waits for the port to come
   back.
3. **Reconnecting while already in CLI mode.** A second `#` would start a comment line, so
   the harness ends it with a newline before sending commands.
4. **Disconnecting must not reboot.** The harness closes the link without `exit`, so
   unsaved RAM changes survive between one-shot commands until `fc save` or `fc discard`.
5. **Profile scope.** `get`/`set` act on the *selected* profile. Scoped operations select
   the profile, act, and restore the previous selection.
6. **`diff` hides defaults.** To verify a `set` back to its default, the harness reads the
   value with `get`, because the parameter is missing from `diff`.

## SITL

`make TARGET=SITL` builds `obj/main/betaflight_SITL.elf`. UART1 is TCP 5761 (CLI and MSP),
RC goes in on UDP 9004, FDM state on UDP 9003, and the EEPROM is `./eeprom.bin` in the
working directory. Run it with `--config file` to load a CLI file, save it and exit.
