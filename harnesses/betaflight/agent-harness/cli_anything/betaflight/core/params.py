"""Parsing Betaflight CLI text: `get` replies and `diff`/`dump` config scripts.

The firmware's own text is the data model. A config script (what `diff all` prints
and what Betaflight Configurator's "Save to File" writes) is a list of CLI lines
grouped into scopes:

    master            settings before any 'profile'/'rateprofile' line
    profile N         PID profile N        ('profile N' line)
    rateprofile N     rate profile N       ('rateprofile N' line)
    battery_profile N battery profile N    ('battery_profile N' line, newer firmware)

Only ``set name = value`` lines are modelled as parameters; every other line
(feature, serial, aux, resource, map, ...) is kept verbatim so a round trip never
drops configuration the harness does not understand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

SCOPE_KINDS = ("master", "profile", "rateprofile", "battery_profile")

_SET_RE = re.compile(r"^set\s+(\S+)\s*=\s*(.*?)\s*$")
_SCOPE_RE = re.compile(r"^(profile|rateprofile|battery_profile)\s+(\d+)\s*$")
_VALUE_RE = re.compile(r"^(\S+) = (.*)$")


def scope_key(kind: str, index: int | None = None) -> str:
    if kind not in SCOPE_KINDS:
        raise ValueError(f"Unknown scope '{kind}', expected one of {', '.join(SCOPE_KINDS)}")
    if kind == "master":
        return "master"
    if index is None or index < 0:
        raise ValueError(f"Scope '{kind}' needs a non-negative index")
    return f"{kind} {index}"


# ── `get` replies ──────────────────────────────────────────────────────


@dataclass
class Param:
    name: str
    value: str
    kind: str = "unknown"          # range | lookup | string | array | unknown
    min: float | None = None
    max: float | None = None
    allowed: list[str] = field(default_factory=list)
    length: tuple[int, int] | None = None
    default: str | None = None
    scope: str = "master"          # 'profile N' / 'rateprofile N' when reported

    def to_dict(self) -> dict:
        d = asdict(self)
        d["length"] = list(self.length) if self.length else None
        return d

    def check(self, value: str) -> str | None:
        """Return a reason the value would be rejected, or None if plausible."""
        if self.kind == "range":
            try:
                num = float(value)
            except ValueError:
                return f"{self.name} needs a number in {fmt_num(self.min)}..{fmt_num(self.max)}"
            if not (self.min <= num <= self.max):
                return f"{self.name}={value} outside {fmt_num(self.min)}..{fmt_num(self.max)}"
        elif self.kind == "lookup":
            if value.upper() not in {a.upper() for a in self.allowed}:
                return f"{self.name}={value} not one of {', '.join(self.allowed)}"
        elif self.kind == "string" and self.length:
            lo, hi = self.length
            if not (lo <= len(value) <= hi):
                return f"{self.name} length {len(value)} outside {lo}..{hi}"
        return None


def fmt_num(x: float | None) -> str:
    if x is None:
        return "?"
    return str(int(x)) if float(x).is_integer() else str(x)


def parse_get(output: str) -> list[Param]:
    """Parse the reply of `get <pattern>` (one or many parameters)."""
    params: list[Param] = []
    cur: Param | None = None
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _VALUE_RE.match(line)
        if m and not line.startswith(("Allowed", "Default", "String", "Array")):
            cur = Param(name=m.group(1), value=m.group(2))
            params.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("Allowed range:"):
            lo, _, hi = line.split(":", 1)[1].partition(" - ")
            cur.kind, cur.min, cur.max = "range", float(lo), float(hi)
        elif line.startswith("Allowed values:"):
            cur.kind = "lookup"
            cur.allowed = [v.strip() for v in line.split(":", 1)[1].split(",") if v.strip()]
        elif line.startswith("String length:"):
            lo, _, hi = line.split(":", 1)[1].partition(" - ")
            cur.kind, cur.length = "string", (int(lo), int(hi))
        elif line.startswith("Array length:"):
            cur.kind = "array"
        elif line.startswith("Default value:"):
            cur.default = line.split(":", 1)[1].strip()
        elif _SCOPE_RE.match(line):
            kind, idx = _SCOPE_RE.match(line).groups()
            cur.scope = scope_key(kind, int(idx))
    return params


# ── config scripts (diff / dump files) ─────────────────────────────────


@dataclass
class ConfigScript:
    header: list[str]                       # '# version' comment block etc.
    lines: list[tuple[str, str]]            # (scope, raw line) in file order

    def settings(self) -> dict[str, dict[str, str]]:
        """scope -> {param: value} for every 'set' line."""
        out: dict[str, dict[str, str]] = {}
        for scope, line in self.lines:
            m = _SET_RE.match(line)
            if m:
                out.setdefault(scope, {})[m.group(1)] = m.group(2)
        return out

    def scopes(self) -> list[str]:
        seen: list[str] = []
        for scope, _ in self.lines:
            if scope not in seen:
                seen.append(scope)
        return seen

    def version(self) -> str | None:
        for line in self.header:
            if line.startswith("# Betaflight"):
                return line[2:].strip()
        return None


def parse_script(text: str) -> ConfigScript:
    header: list[str] = []
    lines: list[tuple[str, str]] = []
    scope = "master"
    started = False
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if not started:
                header.append(line)
            continue
        started = True
        if line in ("batch start", "batch end", "save"):
            continue
        m = _SCOPE_RE.match(line)
        if m:
            scope = scope_key(m.group(1), int(m.group(2)))
            lines.append((scope, line))
            continue
        lines.append((scope, line))
    return ConfigScript(header=header, lines=lines)


def render_script(script: ConfigScript, overrides: dict[str, dict[str, str | None]],
                  version_note: str | None = None) -> str:
    """Render a CLI script: the base lines with overrides applied.

    overrides: scope -> {param: value}; value None drops that 'set' line from the
    script. A 'set' already in the script is replaced in place; new ones go in a
    block at the end, each under its 'profile N' / 'rateprofile N' selector,
    followed by the script's own final selector lines so the active profile the
    file chose is restored. Output is wrapped in 'batch start'/'batch end' so the
    firmware reports every error at the end.
    """
    pending = {s: dict(v) for s, v in overrides.items()}
    out: list[str] = list(script.header)
    if version_note:
        out.append(f"# {version_note}")
    out += ["", "batch start", ""]
    last_selector: dict[str, str] = {}

    for scope, line in script.lines:
        m = _SET_RE.match(line)
        if m and m.group(1) in pending.get(scope, {}):
            value = pending[scope].pop(m.group(1))
            if value is not None:
                out.append(f"set {m.group(1)} = {value}")
            continue
        sel = _SCOPE_RE.match(line)
        if sel:
            last_selector[sel.group(1)] = line
        out.append(line)

    new = {s: {k: v for k, v in kv.items() if v is not None} for s, kv in pending.items()}
    new = {s: kv for s, kv in new.items() if kv}
    if new:
        out += ["", "# changes made with cli-anything-betaflight"]
        for scope in sorted(new, key=lambda s: (s != "master", s)):
            if scope != "master":
                out.append(scope)
            out += [f"set {k} = {v}" for k, v in new[scope].items()]
        restore = [last_selector[k] for k in SCOPE_KINDS[1:] if k in last_selector]
        if any(s != "master" for s in new) and restore:
            out += ["# restore the profile selection of the base script"] + restore
    out += ["", "batch end", ""]
    return "\n".join(out)
