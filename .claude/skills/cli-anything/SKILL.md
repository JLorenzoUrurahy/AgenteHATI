---
name: cli-anything
description: Build, refine, test, validate or list CLI-Anything harnesses - stateful Click CLIs (REPL, --json output, undo/redo, tests) that make a GUI application or source repository agent-usable. Use when the user runs /cli-anything or asks to generate a CLI for some software. Args - "<path-or-github-url>" to build; "refine|test|validate|list <path>" for the other modes.
---

# CLI-Anything

Vendored from https://github.com/HKUDS/CLI-Anything (`cli-anything-plugin/`, commit
34f5195, Apache-2.0; see `LICENSE`). Every path below is relative to this skill's folder
(`.claude/skills/cli-anything/`); wherever the vendored files say `./HARNESS.md` or "the
plugin's HARNESS.md", they mean `.claude/skills/cli-anything/HARNESS.md`.

## Step 1: always read the methodology

Read `HARNESS.md` in full before doing anything else. It is the single source of truth for
architecture, patterns and test standards. Do not improvise.

## Step 2: pick the mode from the arguments

| Arguments | Mode | Follow |
|---|---|---|
| `<local-path>` or `<github-url>` | Build a new harness | `commands/cli-anything.md` |
| `refine <path> [focus]` | Extend an existing harness | `commands/refine.md` |
| `test <path>` | Run and report the harness tests | `commands/test.md` |
| `validate <path>` | Check a harness against HARNESS.md | `commands/validate.md` |
| `list [path]` | List installed/generated harnesses | `commands/list.md` |

If no argument was given, ask for the software source path or GitHub URL. A bare software
name such as "gimp" is not enough.

## Supporting material

- `guides/`: deep dives referenced by HARNESS.md (MCP backend, session locking, previews,
  skill generation, filter translation, timecodes, PyPI publishing, auto-save/dry-run).
- `templates/SKILL.md.template` + `skill_generator.py`: generate the harness's own SKILL.md.
- `repl_skin.py`: copy into the generated harness's `utils/` for the shared REPL look.
- `preview_bundle.py`: preview bundling helper described in `guides/preview-methodology.md`.

## Where to put generated harnesses

Clone target software and write harnesses outside this repository (e.g. the session
scratchpad or a directory the user names) unless the user asks for them to be committed
here. Install generated harnesses into a virtualenv, never with raw pip into a Hermes
environment.
