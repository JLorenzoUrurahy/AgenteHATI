"""Live operations on a connected flight controller (real FC or SITL).

Every function takes a ``Link``: how to reach the FC and how to come back after
the reboot that ``save`` triggers.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..utils import betaflight_backend as backend
from .params import Param, parse_get, parse_script, scope_key, SCOPE_KINDS

_SCOPE_LINE = re.compile(r"^(profile|rateprofile|battery_profile)\s+(\d+)")


@dataclass(frozen=True)
class Link:
    port: str = backend.DEFAULT_PORT
    baud: int = 115200
    timeout: float = 5.0
    sitl_workdir: str | None = None   # set when the port is a SITL we manage
    sitl_binary: str | None = None

    def connect(self) -> backend.BetaflightCLI:
        return backend.BetaflightCLI(self.port, self.baud, self.timeout)

    def after_save(self, wait: float = 20.0) -> None:
        """Bring the FC back after 'save' rebooted it."""
        if self.sitl_workdir:
            backend.sitl_wait_exit(self.sitl_workdir)
            backend.sitl_start(self.sitl_workdir, self.sitl_binary, self.port)
            return
        deadline = time.monotonic() + wait
        time.sleep(2.0)
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                self.connect().close()
                return
            except backend.BackendError as exc:
                last = exc
                time.sleep(0.5)
        raise backend.BackendError(f"FC did not come back after save: {last}")


class ApplyError(backend.BackendError):
    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__(
            f"{len(errors)} line(s) rejected by the FC; nothing was saved: "
            + "; ".join(f"{e['line']} -> {e['error']}" for e in errors[:5])
        )


# ── reads ──────────────────────────────────────────────────────────────


def info(link: Link) -> dict:
    with link.connect() as cli:
        version = cli.run("version")
        status = cli.run("status")
        selection = {k: _selected(cli, k) for k in SCOPE_KINDS[1:]}
    fields: dict[str, str] = {}
    for line in status.splitlines():
        key, sep, val = line.partition(":")
        if sep and key and not key.startswith(" "):
            fields[key.strip()] = val.strip()
    fw = next((l[2:] for l in version.splitlines() if l.startswith("# Betaflight")), version)
    return {
        "port": link.port,
        "firmware": fw.strip(),
        "mcu": fields.get("MCU"),
        "config": fields.get("CONFIG"),
        "arming_disable_flags": (fields.get("Arming disable flags") or "").split(),
        "selected": selection,
    }


def _selected(cli: backend.BetaflightCLI, kind: str) -> int | None:
    try:
        out = cli.run(kind)
    except backend.CommandError:
        return None          # firmware without this profile kind
    m = _SCOPE_LINE.match(out.strip().splitlines()[-1] if out.strip() else "")
    return int(m.group(2)) if m else None


class _InScope:
    """Select a profile for the duration of a block, then restore the selection."""

    def __init__(self, cli: backend.BetaflightCLI, scope: str):
        self.cli, self.scope = cli, scope
        self.kind, _, idx = scope.partition(" ")
        self.index = int(idx) if idx else None
        self.prev: int | None = None

    def __enter__(self):
        if self.kind != "master":
            self.prev = _selected(self.cli, self.kind)
            self.cli.run(f"{self.kind} {self.index}")
        return self

    def __exit__(self, *exc):
        if self.kind != "master" and self.prev is not None and self.prev != self.index:
            self.cli.run(f"{self.kind} {self.prev}")


def get(link: Link, name: str, kind: str = "master", index: int | None = None) -> Param:
    scope = scope_key(kind, index)
    with link.connect() as cli, _InScope(cli, scope):
        params = parse_get(cli.run(f"get {name}"))
    exact = [p for p in params if p.name == name]
    if not exact:
        near = ", ".join(p.name for p in params[:10])
        raise backend.BackendError(
            f"No parameter named '{name}'" + (f"; similar: {near}" if near else "")
        )
    param = exact[0]
    if scope != "master":
        param.scope = scope
    return param


def find(link: Link, pattern: str) -> list[Param]:
    with link.connect() as cli:
        try:
            return parse_get(cli.run(f"get {pattern}"))
        except backend.CommandError:
            return []


def pull(link: Link, dump: bool = False) -> str:
    """The FC's config as a CLI script: 'diff all' (changes) or 'dump all'."""
    with link.connect() as cli:
        return cli.run("dump all" if dump else "diff all", timeout=60) + "\n"


# ── writes ─────────────────────────────────────────────────────────────


def set_live(link: Link, name: str, value: str, kind: str = "master",
             index: int | None = None, save: bool = False) -> dict:
    """Set one parameter in RAM (and optionally save, which reboots)."""
    scope = scope_key(kind, index)
    with link.connect() as cli, _InScope(cli, scope):
        before = [p for p in parse_get(cli.run(f"get {name}")) if p.name == name]
        if not before:
            raise backend.BackendError(f"No parameter named '{name}'")
        cli.run(f"set {name} = {value}")
        after = [p for p in parse_get(cli.run(f"get {name}")) if p.name == name][0]
    # Without --profile the firmware edits the selected profile and says which.
    result = {"scope": scope if scope != "master" else after.scope,
              "name": name, "old": before[0].value,
              "new": after.value, "saved": False}
    if save:
        save_and_reboot(link)
        result["saved"] = True
        result["verified"] = get(link, name, kind, index).value == after.value
    return result


def save_and_reboot(link: Link) -> dict:
    with link.connect() as cli:
        out = cli.save()
    link.after_save()
    return {"saved": True, "output": out}


def discard(link: Link) -> None:
    """'exit' reboots without saving, dropping every unsaved change."""
    cli = link.connect()
    cli.transport.write(b"exit\r\n")
    time.sleep(0.5)
    cli.close()
    link.after_save()


def apply_script(link: Link, script: str, save: bool = True) -> dict:
    """Paste a CLI script line by line; save only if the FC accepted every line.

    On any rejected line the FC is rebooted without saving ('exit'), so a
    half-applied config never survives.
    """
    lines = [l.strip() for l in script.replace("\r\n", "\n").split("\n")]
    lines = [l for l in lines if l and not l.startswith("#") and l != "save"]
    errors: list[dict] = []
    with link.connect() as cli:
        for line in lines:
            out = cli.run(line, timeout=30, check=False)
            if backend.ERROR_MARK in out and not line.startswith("batch end"):
                errors.append({"line": line, "error": backend.first_error_line(out)})
    if errors:
        discard(link)
        raise ApplyError(errors)
    result = {"lines_sent": len(lines), "saved": False, "errors": []}
    if save:
        save_and_reboot(link)
        result["saved"] = True
        live = parse_script(pull(link)).settings()
        wanted = parse_script(script).settings()
        mismatches = [
            {"scope": s, "name": n, "wanted": v, "actual": live.get(s, {}).get(n)}
            for s, kv in wanted.items() for n, v in kv.items()
            if live.get(s, {}).get(n, None) not in (v,) and not _is_default(link, s, n, v)
        ]
        result["verified"] = not mismatches
        result["mismatches"] = mismatches
    return result


def _is_default(link: Link, scope: str, name: str, value: str) -> bool:
    """A 'set' to the default value does not show in 'diff'; check it directly."""
    kind, _, idx = scope.partition(" ")
    try:
        return get(link, name, kind, int(idx) if idx else None).value.upper() == value.upper()
    except backend.BackendError:
        return False


def validate(link: Link, effective_changes: list[dict]) -> list[dict]:
    """Check pending changes against the FC's own metadata (names, ranges, values)."""
    issues: list[dict] = []
    with link.connect() as cli:
        by_scope: dict[str, list[dict]] = {}
        for ch in effective_changes:
            if ch["value"] is not None:
                by_scope.setdefault(ch["scope"], []).append(ch)
        for scope, items in by_scope.items():
            with _InScope(cli, scope):
                for ch in items:
                    try:
                        found = [p for p in parse_get(cli.run(f"get {ch['name']}"))
                                 if p.name == ch["name"]]
                    except backend.CommandError:
                        found = []
                    if not found:
                        issues.append({**ch, "problem": "unknown parameter on this firmware"})
                        continue
                    reason = found[0].check(ch["value"])
                    if reason:
                        issues.append({**ch, "problem": reason, "current": found[0].value})
    return issues
