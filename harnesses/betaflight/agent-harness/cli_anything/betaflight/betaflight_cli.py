"""cli-anything-betaflight: configure Betaflight flight controllers from the command line.

Works against a real FC on USB serial or the Betaflight SITL build over TCP.
Run with no arguments for the interactive REPL.
"""

from __future__ import annotations

import functools
import json
import os
import shlex
import sys

import click

from . import __version__
from .core import fc
from .core.params import Param, fmt_num
from .core.project import Project, ProjectError
from .utils import betaflight_backend as backend

DEFAULT_SITL_DIR = os.path.join(os.path.expanduser("~"), ".cli-anything-betaflight", "sitl")


class State:
    def __init__(self, json_mode: bool, port: str, baud: int, project: str | None,
                 sitl_dir: str, dry_run: bool, timeout: float):
        self.json = json_mode
        self.port = port
        self.baud = baud
        self.project_path = project
        self.sitl_dir = sitl_dir
        self.dry_run = dry_run
        self.timeout = timeout

    def link(self) -> fc.Link:
        managed = None
        if self.port.startswith("tcp://"):
            info = backend.sitl_status(self.sitl_dir)
            if info and info.port == self.port:
                managed = info
        return fc.Link(
            port=self.port, baud=self.baud, timeout=self.timeout,
            sitl_workdir=managed.workdir if managed else None,
            sitl_binary=managed.binary if managed else None,
        )

    def project(self) -> Project:
        if not self.project_path:
            raise ProjectError("No project: pass --project FILE (or 'project new -o FILE')")
        return Project.open(self.project_path)

    def save_project(self, proj: Project) -> bool:
        """Auto-save after one-shot mutations unless --dry-run."""
        if self.dry_run:
            return False
        proj.save()
        return True


pass_state = click.make_pass_decorator(State)


def emit(state: State, data, human=None) -> None:
    if state.json:
        click.echo(json.dumps(data, indent=2, default=str))
    elif human is not None:
        human(data)
    else:
        click.echo(data if isinstance(data, str) else json.dumps(data, indent=2, default=str))


def handle_errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        ctx = click.get_current_context()
        state = ctx.find_object(State)
        try:
            return fn(*args, **kwargs)
        except (backend.BackendError, ProjectError, ValueError) as exc:
            payload = {"ok": False, "error": str(exc), "type": type(exc).__name__}
            if isinstance(exc, fc.ApplyError):
                payload["rejected"] = exc.errors
            if state and state.json:
                click.echo(json.dumps(payload, indent=2))
            else:
                click.secho(f"✗ {exc}", fg="red", err=True)
            ctx.exit(1)
    return wrapper


def scope_options(fn):
    fn = click.option("--battery-profile", "battery_profile", type=click.IntRange(0, 7),
                      help="Battery profile index.")(fn)
    fn = click.option("--rateprofile", type=click.IntRange(0, 7), help="Rate profile index.")(fn)
    fn = click.option("--profile", type=click.IntRange(0, 7), help="PID profile index.")(fn)
    return fn


def resolve_scope(profile, rateprofile, battery_profile) -> tuple[str, int | None]:
    given = [(k, v) for k, v in (("profile", profile), ("rateprofile", rateprofile),
                                 ("battery_profile", battery_profile)) if v is not None]
    if len(given) > 1:
        raise click.UsageError("Use only one of --profile / --rateprofile / --battery-profile")
    return given[0] if given else ("master", None)


def _param_line(p: Param) -> str:
    if p.kind == "range":
        meta = f"range {fmt_num(p.min)}..{fmt_num(p.max)}"
    elif p.kind == "lookup":
        meta = "one of " + ", ".join(p.allowed)
    elif p.kind == "string" and p.length:
        meta = f"string, length {p.length[0]}..{p.length[1]}"
    else:
        meta = p.kind
    extra = f"  [{p.scope}]" if p.scope != "master" else ""
    dflt = f"  (default {p.default})" if p.default is not None else ""
    return f"{p.name} = {p.value}{extra}{dflt}\n    {meta}"


# ── root ───────────────────────────────────────────────────────────────


@click.group(invoke_without_command=True)
@click.option("--json", "json_mode", is_flag=True, help="Machine-readable JSON output.")
@click.option("--port", "-p", default=backend.DEFAULT_PORT, show_default=True,
              envvar="BETAFLIGHT_PORT",
              help="Serial device (/dev/ttyACM0, COM3) or tcp://HOST:PORT for SITL.")
@click.option("--baud", default=115200, show_default=True, help="Serial baud rate.")
@click.option("--project", "project", type=click.Path(dir_okay=False),
              help="Config project file (JSON) for 'project' commands.")
@click.option("--sitl-dir", default=DEFAULT_SITL_DIR, show_default=True,
              help="Working dir of the managed SITL (holds its eeprom.bin).")
@click.option("--timeout", default=5.0, show_default=True, help="Seconds to wait for the FC.")
@click.option("--dry-run", is_flag=True, help="Do not auto-save project changes.")
@click.version_option(__version__, prog_name="cli-anything-betaflight")
@click.pass_context
def cli(ctx, json_mode, port, baud, project, sitl_dir, timeout, dry_run):
    """Configure Betaflight flight controllers (real FC over USB, or SITL)."""
    ctx.obj = State(json_mode, port, baud, project, sitl_dir, dry_run, timeout)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ── sitl ───────────────────────────────────────────────────────────────


@cli.group()
def sitl():
    """Run the Betaflight SITL firmware locally (for testing without a drone)."""


@sitl.command("start")
@click.option("--binary", type=click.Path(exists=True, dir_okay=False),
              help="Path to betaflight_SITL.elf (default: $BETAFLIGHT_SITL or PATH).")
@click.option("--fresh", is_flag=True, help="Delete eeprom.bin first (factory defaults).")
@pass_state
@handle_errors
def sitl_start(state, binary, fresh):
    """Start SITL; its CLI listens on tcp://127.0.0.1:5761."""
    if fresh:
        backend.sitl_stop(state.sitl_dir)
        eeprom = os.path.join(state.sitl_dir, "eeprom.bin")
        if os.path.exists(eeprom):
            os.remove(eeprom)
    info = backend.sitl_start(state.sitl_dir, binary, state.port)
    data = {"ok": True, "pid": info.pid, "port": info.port, "workdir": info.workdir,
            "binary": info.binary}
    emit(state, data, lambda d: click.echo(f"✓ SITL running (pid {d['pid']}) on {d['port']}"))


@sitl.command("stop")
@pass_state
@handle_errors
def sitl_stop(state):
    """Stop the managed SITL."""
    stopped = backend.sitl_stop(state.sitl_dir)
    emit(state, {"ok": True, "stopped": stopped},
         lambda d: click.echo("✓ SITL stopped" if stopped else "SITL was not running"))


@sitl.command("status")
@pass_state
@handle_errors
def sitl_status(state):
    """Show whether the managed SITL is running."""
    info = backend.sitl_status(state.sitl_dir)
    data = {"running": bool(info), **({"pid": info.pid, "port": info.port,
                                        "workdir": info.workdir} if info else {})}
    emit(state, data, lambda d: click.echo(
        f"running (pid {d['pid']}) on {d['port']}" if d["running"] else "not running"))


# ── fc ─────────────────────────────────────────────────────────────────


@cli.group("fc")
def fc_group():
    """Flight controller: info, save, discard."""


@fc_group.command("info")
@pass_state
@handle_errors
def fc_info(state):
    """Firmware version, MCU, config size, arming flags, selected profiles."""
    data = fc.info(state.link())

    def human(d):
        click.echo(f"Firmware: {d['firmware']}")
        click.echo(f"MCU:      {d['mcu']}")
        click.echo(f"Config:   {d['config']}")
        sel = ", ".join(f"{k}={v}" for k, v in d["selected"].items() if v is not None)
        click.echo(f"Selected: {sel}")
        click.echo(f"Arming disabled by: {' '.join(d['arming_disable_flags']) or '-'}")
    emit(state, data, human)


@fc_group.command("save")
@pass_state
@handle_errors
def fc_save(state):
    """Write the FC's current settings to EEPROM (the FC reboots)."""
    data = fc.save_and_reboot(state.link())
    emit(state, {"ok": True, **data}, lambda d: click.echo("✓ Saved; FC rebooted"))


@fc_group.command("discard")
@pass_state
@handle_errors
def fc_discard(state):
    """Reboot without saving, dropping every unsaved 'param set'."""
    fc.discard(state.link())
    emit(state, {"ok": True, "discarded": True},
         lambda d: click.echo("✓ Unsaved changes discarded; FC rebooted"))


# ── param (live) ───────────────────────────────────────────────────────


@cli.group()
def param():
    """Read and change parameters on the connected FC."""


@param.command("get")
@click.argument("name")
@scope_options
@pass_state
@handle_errors
def param_get(state, name, profile, rateprofile, battery_profile):
    """Show a parameter's value, allowed range/values and default."""
    kind, idx = resolve_scope(profile, rateprofile, battery_profile)
    p = fc.get(state.link(), name, kind, idx)
    emit(state, p.to_dict(), lambda _: click.echo(_param_line(p)))


@param.command("find")
@click.argument("pattern")
@pass_state
@handle_errors
def param_find(state, pattern):
    """List every parameter whose name contains PATTERN."""
    params = fc.find(state.link(), pattern)
    emit(state, {"pattern": pattern, "count": len(params),
                 "params": [p.to_dict() for p in params]},
         lambda d: click.echo("\n".join(_param_line(p) for p in params)
                              or f"No parameter matches '{pattern}'"))


@param.command("set")
@click.argument("name")
@click.argument("value")
@scope_options
@click.option("--save", "save", is_flag=True, help="Save to EEPROM afterwards (reboots).")
@pass_state
@handle_errors
def param_set(state, name, value, profile, rateprofile, battery_profile, save):
    """Set a parameter on the FC (RAM only unless --save)."""
    kind, idx = resolve_scope(profile, rateprofile, battery_profile)
    data = fc.set_live(state.link(), name, value, kind, idx, save=save)

    def human(d):
        click.echo(f"✓ {d['name']}: {d['old']} → {d['new']}  [{d['scope']}]")
        if not d["saved"]:
            click.echo("  not saved yet: run 'fc save' (or --save) to keep it")
    emit(state, {"ok": True, **data}, human)


# ── backup ─────────────────────────────────────────────────────────────


@cli.group()
def backup():
    """Back up and restore the FC configuration as a CLI script."""


@backup.command("pull")
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False))
@click.option("--dump", is_flag=True, help="'dump all' (every value) instead of 'diff all'.")
@pass_state
@handle_errors
def backup_pull(state, output, dump):
    """Save the FC config to a file Betaflight Configurator can also load."""
    text = fc.pull(state.link(), dump=dump)
    with open(output, "w") as f:
        f.write(text)
    data = {"ok": True, "output": os.path.abspath(output), "bytes": len(text.encode()),
            "lines": len(text.splitlines()), "kind": "dump all" if dump else "diff all"}
    emit(state, data, lambda d: click.echo(f"✓ {d['kind']} → {d['output']} ({d['lines']} lines)"))


@backup.command("restore")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--no-save", is_flag=True, help="Apply in RAM only.")
@pass_state
@handle_errors
def backup_restore(state, file, no_save):
    """Apply a backup script; saves only if the FC accepts every line."""
    with open(file) as f:
        text = f.read()
    data = fc.apply_script(state.link(), text, save=not no_save)
    emit(state, {"ok": True, **data}, lambda d: click.echo(
        f"✓ {d['lines_sent']} lines applied" + (", saved and verified" if d.get("verified")
                                                 else ", saved" if d["saved"] else " (not saved)")))


# ── project (offline config editing) ───────────────────────────────────


@cli.group()
def project():
    """Edit a config offline with undo/redo, then validate and apply it."""


@project.command("new")
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False))
@click.option("--name", default=None, help="Project name (default: file name).")
@click.option("--from", "from_file", type=click.Path(exists=True, dir_okay=False),
              help="Start from a diff/dump file.")
@click.option("--pull", "pull_fc", is_flag=True, help="Start from the connected FC's 'diff all'.")
@pass_state
@handle_errors
def project_new(state, output, name, from_file, pull_fc):
    """Create a project from a backup file, the live FC, or empty."""
    if from_file and pull_fc:
        raise click.UsageError("Use --from or --pull, not both")
    name = name or os.path.splitext(os.path.basename(output))[0]
    if from_file:
        with open(from_file) as f:
            proj = Project.new(name, f.read(), source=os.path.abspath(from_file))
    elif pull_fc:
        proj = Project.new(name, fc.pull(state.link()), source=state.port)
    else:
        proj = Project.new(name)
    proj.save(output)
    state.project_path = output
    emit(state, {"ok": True, **proj.info()},
         lambda d: click.echo(f"✓ Project '{d['name']}' → {d['path']} "
                              f"({d['base_settings']} settings from {d['source']})"))


@project.command("info")
@pass_state
@handle_errors
def project_info(state):
    """Summary: source, firmware, scopes, pending changes, history depth."""
    data = state.project().info()
    emit(state, data, lambda d: click.echo("\n".join(f"{k:16} {v}" for k, v in d.items())))


@project.command("show")
@click.option("--filter", "pattern", default="", help="Only names containing this text.")
@pass_state
@handle_errors
def project_show(state, pattern):
    """Effective settings: base script plus pending changes."""
    eff = state.project().effective()
    eff = {s: {k: v for k, v in kv.items() if pattern in k} for s, kv in eff.items()}
    eff = {s: kv for s, kv in eff.items() if kv}

    def human(d):
        for scope, kv in d.items():
            click.echo(f"[{scope}]")
            for k, v in kv.items():
                click.echo(f"  {k} = {v}")
    emit(state, eff, human)


@project.command("changes")
@pass_state
@handle_errors
def project_changes(state):
    """Pending changes against the base script."""
    rows = state.project().change_list()

    def human(rows):
        if not rows:
            click.echo("No pending changes")
        for r in rows:
            arrow = "(removed)" if r["value"] is None else r["value"]
            click.echo(f"[{r['scope']}] {r['name']}: {r['base'] or '(fc value)'} → {arrow}")
    emit(state, rows, human)


@project.command("set")
@click.argument("name")
@click.argument("value")
@scope_options
@pass_state
@handle_errors
def project_set(state, name, value, profile, rateprofile, battery_profile):
    """Stage NAME = VALUE in the project (no FC needed)."""
    kind, idx = resolve_scope(profile, rateprofile, battery_profile)
    proj = state.project()
    data = proj.set(name, value, kind, idx)
    saved = state.save_project(proj)
    emit(state, {"ok": True, **data, "saved": saved},
         lambda d: click.echo(f"✓ [{d['scope']}] {d['name']} = {d['value']}"))


@project.command("unset")
@click.argument("name")
@scope_options
@pass_state
@handle_errors
def project_unset(state, name, profile, rateprofile, battery_profile):
    """Revert a pending change, or drop a 'set' line from the base script."""
    kind, idx = resolve_scope(profile, rateprofile, battery_profile)
    proj = state.project()
    data = proj.unset(name, kind, idx)
    saved = state.save_project(proj)
    emit(state, {"ok": True, **data, "saved": saved},
         lambda d: click.echo(f"✓ [{d['scope']}] {d['name']} {d['action']}"))


@project.command("clear")
@pass_state
@handle_errors
def project_clear(state):
    """Drop every pending change (undoable)."""
    proj = state.project()
    n = proj.clear()
    saved = state.save_project(proj)
    emit(state, {"ok": True, "cleared": n, "saved": saved},
         lambda d: click.echo(f"✓ Cleared {n} change(s)"))


@project.command("undo")
@pass_state
@handle_errors
def project_undo(state):
    proj = state.project()
    label = proj.undo()
    saved = state.save_project(proj)
    emit(state, {"ok": True, "undone": label, "saved": saved},
         lambda d: click.echo(f"✓ Undid: {label}"))


@project.command("redo")
@pass_state
@handle_errors
def project_redo(state):
    proj = state.project()
    label = proj.redo()
    saved = state.save_project(proj)
    emit(state, {"ok": True, "redone": label, "saved": saved},
         lambda d: click.echo(f"✓ Redid: {label}"))


@project.command("history")
@pass_state
@handle_errors
def project_history(state):
    """Undo history, oldest first."""
    hist = state.project().history()
    emit(state, hist, lambda h: click.echo("\n".join(f"{i+1:3}. {l}" for i, l in enumerate(h))
                                           or "No history"))


@project.command("export")
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False))
@pass_state
@handle_errors
def project_export(state, output):
    """Write the CLI script (base + changes) to paste into any Betaflight CLI."""
    text = state.project().render()
    with open(output, "w") as f:
        f.write(text)
    emit(state, {"ok": True, "output": os.path.abspath(output), "lines": len(text.splitlines())},
         lambda d: click.echo(f"✓ Script → {d['output']} ({d['lines']} lines)"))


@project.command("validate")
@pass_state
@handle_errors
def project_validate(state):
    """Check pending changes against the connected FC's names, ranges and values."""
    proj = state.project()
    issues = fc.validate(state.link(), proj.change_list())
    data = {"ok": not issues, "checked": len(proj.change_list()), "issues": issues}

    def human(d):
        if not issues:
            click.echo(f"✓ {d['checked']} change(s) valid on this FC")
        for i in issues:
            click.secho(f"✗ [{i['scope']}] {i['name']} = {i['value']}: {i['problem']}", fg="red")
    emit(state, data, human)
    if issues:
        click.get_current_context().exit(1)


@project.command("apply")
@click.option("--no-save", is_flag=True, help="Apply in RAM only, do not save.")
@click.option("--skip-validate", is_flag=True, help="Skip the pre-check against the FC.")
@pass_state
@handle_errors
def project_apply(state, no_save, skip_validate):
    """Validate, send the script as one batch, save, verify, rebase the project."""
    proj = state.project()
    link = state.link()
    if not skip_validate:
        issues = fc.validate(link, proj.change_list())
        if issues:
            raise fc.ApplyError([{"line": f"set {i['name']} = {i['value']}",
                                  "error": i["problem"]} for i in issues])
    data = fc.apply_script(link, proj.render(), save=not no_save)
    if data["saved"] and data.get("verified") and not state.dry_run:
        proj.rebase(fc.pull(link), source=state.port)
        proj.save()
        data["rebased"] = True
    emit(state, {"ok": True, **data}, lambda d: click.echo(
        f"✓ Applied {d['lines_sent']} lines"
        + (", saved, verified and project rebased on the FC" if d.get("rebased")
           else ", saved" if d["saved"] else " (RAM only, not saved)")
        + "".join(f"\n  ✗ {m['scope']} {m['name']}: wanted {m['wanted']}, got {m['actual']}"
                  for m in d.get("mismatches", []))))


# ── REPL ───────────────────────────────────────────────────────────────


@cli.command(hidden=True)
@pass_state
def repl(state):
    """Interactive mode (default when no command is given)."""
    from .utils.repl_skin import ReplSkin

    skin = ReplSkin("betaflight", version=__version__)
    skin.print_banner()
    skin.info(f"Port: {state.port}" + (f"   Project: {state.project_path}"
                                       if state.project_path else ""))
    pt = skin.create_prompt_session()
    commands = {name: (c.help or "").split("\n")[0] for name, c in cli.commands.items()
                if not c.hidden}
    while True:
        try:
            line = skin.get_input(pt, project_name=os.path.basename(state.project_path or ""))
        except (EOFError, KeyboardInterrupt):
            break
        line = line.strip()
        if not line:
            continue
        if line in ("quit", "exit", "q"):
            break
        if line in ("help", "?"):
            skin.help(commands)
            continue
        try:
            args = shlex.split(line)
        except ValueError as exc:
            skin.error(str(exc))
            continue
        base = ["--port", state.port, "--sitl-dir", state.sitl_dir, "--timeout", str(state.timeout)]
        if state.json:
            base.append("--json")
        if state.project_path:
            base += ["--project", state.project_path]
        if state.dry_run:
            base.append("--dry-run")
        try:
            cli.main(base + args, standalone_mode=False, obj=None)
        except click.exceptions.Exit:
            pass
        except click.ClickException as exc:
            exc.show()
        except SystemExit:
            pass
        if args[:2] == ["project", "new"] and "-o" in args:
            state.project_path = args[args.index("-o") + 1]
    skin.print_goodbye()


def main() -> None:
    cli(prog_name="cli-anything-betaflight")


if __name__ == "__main__":
    main()
