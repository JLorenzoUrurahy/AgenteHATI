# cli-anything-betaflight: test plan and results

## Test Inventory Plan

- `test_core.py`: about 30 unit tests. They use synthetic CLI text only, with no FC or SITL.
- `test_full_e2e.py`: about 16 end-to-end tests against the real Betaflight SITL firmware.
  Half of them go through the installed `cli-anything-betaflight` command in a subprocess.

The E2E tests start a fresh SITL (`betaflight_SITL.elf`, built with `make TARGET=SITL`) in a
temporary directory. Its CLI is on TCP port 5761. A missing binary makes the tests fail, not
skip. Set `BETAFLIGHT_SITL` or put `betaflight_SITL` on PATH. Port 5761 must be free.

## Unit Test Plan

### `core/params.py`: about 16 tests
- `parse_get`: range, lookup, string and array parameters, and `Default value:`. A
  `profile N` scope line. Several parameters in one reply. Empty output.
- `Param.check`: a range value at both edges, outside the range, and not a number. A lookup
  value (case-insensitive) and an unknown value. String length bounds.
- `scope_key`: master, profile and rateprofile. A missing index and an unknown kind raise.
- `parse_script`: header, scopes, `set` lines and verbatim lines kept. `batch`/`save`
  dropped. `defaults nosave` kept.
- `render_script`: a set is replaced in place. An unset drops the line. New sets are added
  under their profile selector, then the final selection is restored. The output is wrapped
  in `batch start`/`batch end`. A script with no changes keeps every line.

### `core/project.py`: about 12 tests
- `new`/`save`/`open` round trip. A bad format, a missing file or bad JSON raises.
- `set`/`unset`: reverting a pending change versus removing a base line. An unknown name, a
  bad name or an empty value raises.
- `undo`/`redo` stack, including that redo is cleared by a new edit. `rebase` is undoable
  and restores the base script.
- `effective` merges base and changes. `info` counts. `render` keeps the changes.
- `_locked_save_json` writes valid JSON over a longer previous file (no leftover tail).

### `utils/betaflight_backend.py`: about 3 tests
- `first_error_line` extraction. A bad `tcp://` URL is rejected. `find_sitl` error text
  includes build instructions.

## E2E Test Plan (real firmware: Betaflight SITL)

What the tests check: values read back from the firmware's own CLI after reboots, the
`eeprom.bin` the firmware writes (size 32768, changed after a save), and backup files whose
`# Betaflight` header and `set` lines are re-parsed.

- Live get/find/set with range and lookup metadata coming from the firmware.
- `--save` survives a reboot (SITL process restart). An unsaved set is lost after `fc discard`.
- `backup pull` (`diff all` and `dump all`). The file is a valid script with the firmware
  version header, and `dump all` lists more than 500 `set` lines.
- `backup restore` of a file with invalid lines: every rejected line is reported, nothing is
  saved, and `eeprom.bin` is unchanged byte for byte.
- `project validate` flags out-of-range values, unknown lookup values and unknown names.
- `project apply` saves, reboots, verifies and rebases. The values persist.

## Realistic Workflow Scenarios

1. **Tune a new quad (PID + rates)**
   - Simulates: a pilot staging PID and rate changes offline, then flashing them in one go.
   - Operations: `project new --pull` → `project set p_roll 58 --profile 0` →
     `set roll_rc_rate 120 --rateprofile 0` → `set gyro_lpf1_static_hz 2000` (bad) →
     `validate` (fails) → `undo` → `validate` (passes) → `apply`.
   - Verified: the FC reports the new values after the reboot, the selected profile is
     unchanged, and the project has no pending changes and its base is the new `diff all`.
2. **Backup → wreck → restore**
   - Simulates: saving a known-good config, breaking it, and recovering it.
   - Operations: `backup pull good.txt` → `param set ... --save` (several) →
     `backup restore good.txt`.
   - Verified: the values match the backup after the reboot, and the restore reports
     `verified: true`.
3. **Second profile setup**
   - Simulates: setting up PID profile 2 for a heavier battery without touching profile 0.
   - Operations: `project set p_roll 70 --profile 2` → `apply`.
   - Verified: profile 2 has p_roll = 70, profile 0 still has the default, and the active
     profile is still 0.
4. **Bad paste protection**
   - Simulates: pasting a config made for another firmware or a typo-laden snippet.
   - Operations: `backup restore bad.txt`.
   - Verified: exit code 1, the JSON lists the rejected lines, and `eeprom.bin` is identical.

## Test Results

Run on 2026-12-03, Linux, Python 3.13, against Betaflight SITL built from
`betaflight/betaflight@43be03a` (firmware 2027.6.0), with
`CLI_ANYTHING_FORCE_INSTALLED=1 python -m pytest cli_anything/betaflight/tests -v --tb=no`:

```
cli_anything/betaflight/tests/test_core.py::test_parse_get_many_kinds PASSED [  1%]
cli_anything/betaflight/tests/test_core.py::test_parse_get_profile_scope PASSED [  3%]
cli_anything/betaflight/tests/test_core.py::test_parse_get_array_and_empty PASSED [  5%]
cli_anything/betaflight/tests/test_core.py::test_param_to_dict_is_json PASSED [  7%]
cli_anything/betaflight/tests/test_core.py::test_range_check[0-True] PASSED [  9%]
cli_anything/betaflight/tests/test_core.py::test_range_check[1000-True] PASSED [ 10%]
cli_anything/betaflight/tests/test_core.py::test_range_check[1001-False] PASSED [ 12%]
cli_anything/betaflight/tests/test_core.py::test_range_check[-1-False] PASSED [ 14%]
cli_anything/betaflight/tests/test_core.py::test_range_check[abc-False] PASSED [ 16%]
cli_anything/betaflight/tests/test_core.py::test_range_check[250.5-True] PASSED [ 18%]
cli_anything/betaflight/tests/test_core.py::test_lookup_check_case_insensitive PASSED [ 20%]
cli_anything/betaflight/tests/test_core.py::test_string_length_check PASSED [ 21%]
cli_anything/betaflight/tests/test_core.py::test_scope_key PASSED        [ 23%]
cli_anything/betaflight/tests/test_core.py::test_parse_script_structure PASSED [ 25%]
cli_anything/betaflight/tests/test_core.py::test_parse_script_crlf PASSED [ 27%]
cli_anything/betaflight/tests/test_core.py::test_render_no_changes_keeps_lines PASSED [ 29%]
cli_anything/betaflight/tests/test_core.py::test_render_replace_in_place PASSED [ 30%]
cli_anything/betaflight/tests/test_core.py::test_render_unset_drops_line PASSED [ 32%]
cli_anything/betaflight/tests/test_core.py::test_render_new_scoped_settings_restore_selection PASSED [ 34%]
cli_anything/betaflight/tests/test_core.py::test_render_master_only_needs_no_restore PASSED [ 36%]
cli_anything/betaflight/tests/test_core.py::test_project_roundtrip PASSED [ 38%]
cli_anything/betaflight/tests/test_core.py::test_project_open_errors PASSED [ 40%]
cli_anything/betaflight/tests/test_core.py::test_project_set_and_changes PASSED [ 41%]
cli_anything/betaflight/tests/test_core.py::test_project_set_rejects_bad_input[-1] PASSED [ 43%]
cli_anything/betaflight/tests/test_core.py::test_project_set_rejects_bad_input[a b-1] PASSED [ 45%]
cli_anything/betaflight/tests/test_core.py::test_project_set_rejects_bad_input[a=b-1] PASSED [ 47%]
cli_anything/betaflight/tests/test_core.py::test_project_set_rejects_bad_input[ok-] PASSED [ 49%]
cli_anything/betaflight/tests/test_core.py::test_project_unset_pending_vs_base PASSED [ 50%]
cli_anything/betaflight/tests/test_core.py::test_project_undo_redo PASSED [ 52%]
cli_anything/betaflight/tests/test_core.py::test_project_rebase_is_undoable PASSED [ 54%]
cli_anything/betaflight/tests/test_core.py::test_project_clear PASSED    [ 56%]
cli_anything/betaflight/tests/test_core.py::test_project_render_contains_change PASSED [ 58%]
cli_anything/betaflight/tests/test_core.py::test_locked_save_json_truncates PASSED [ 60%]
cli_anything/betaflight/tests/test_core.py::test_first_error_line PASSED [ 61%]
cli_anything/betaflight/tests/test_core.py::test_bad_tcp_url PASSED      [ 63%]
cli_anything/betaflight/tests/test_core.py::test_find_sitl_missing PASSED [ 65%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_get_metadata_from_firmware PASSED [ 67%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_profile_scoped_get PASSED [ 69%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_find PASSED [ 70%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_set_save_survives_reboot PASSED [ 72%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_unsaved_set_is_discarded PASSED [ 74%]
cli_anything/betaflight/tests/test_full_e2e.py::TestLiveParams::test_unknown_param PASSED [ 76%]
cli_anything/betaflight/tests/test_full_e2e.py::TestBackups::test_diff_and_dump PASSED [ 78%]
cli_anything/betaflight/tests/test_full_e2e.py::TestBackups::test_bad_restore_saves_nothing PASSED [ 80%]
cli_anything/betaflight/tests/test_full_e2e.py::TestBackups::test_backup_wreck_restore PASSED [ 81%]
cli_anything/betaflight/tests/test_full_e2e.py::TestProjectWorkflow::test_tune_new_quad PASSED [ 83%]
cli_anything/betaflight/tests/test_full_e2e.py::TestProjectWorkflow::test_second_profile_untouched_first PASSED [ 85%]
cli_anything/betaflight/tests/test_full_e2e.py::TestProjectWorkflow::test_validate_catches_lookup_and_name PASSED [ 87%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_help PASSED [ 89%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_sitl_lifecycle PASSED [ 90%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_full_project_workflow PASSED [ 92%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_dry_run_does_not_save_project PASSED [ 94%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_backup_pull_and_bad_restore PASSED [ 96%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_live_param_set_save PASSED [ 98%]
cli_anything/betaflight/tests/test_full_e2e.py::TestCLISubprocess::test_error_json PASSED [100%]

======================== 55 passed in 208.26s (0:03:28) ========================
```

## Summary Statistics

- 55 tests: 36 unit and 19 E2E (7 of them through the installed `cli-anything-betaflight` command).
- 100% passed in 208 s. The E2E time is mostly the firmware rebooting after each `save`.
- Two bugs were found by the tests and fixed before this run: `project unset` lost the removal of a base-script line, and `param set` reported the `master` scope for profile parameters.

## Coverage Notes

- **Real USB hardware was not tested.** The serial transport (pyserial) uses the same CLI protocol as SITL but was not run against a physical FC. Reconnecting after `save` on USB relies on the port coming back within 20 s.
- `battery_profile` scopes are parsed and rendered but have no E2E test.
- The REPL was only smoke-tested by hand with piped input. It has no automated test.
- Array parameters are reported (`kind: array`), but their values are not checked by `validate`.
