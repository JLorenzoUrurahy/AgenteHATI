"""Config project: a base Betaflight config script plus pending parameter changes.

A project is a JSON file. It holds the base script verbatim (a `diff all` pulled
from an FC, or a backup file from Betaflight Configurator) and a set of pending
changes per scope. Changes are edited offline with full undo/redo, checked
against the real FC, then applied as one batch.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import os

from .params import ConfigScript, parse_script, render_script, scope_key

FORMAT = "cli-anything-betaflight/project-v1"
MAX_HISTORY = 100


def _locked_save_json(path: str, data: dict) -> None:
    """Write JSON under an exclusive lock; truncate only once the lock is held."""
    try:
        f = open(path, "r+")
    except FileNotFoundError:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        f = open(path, "w")
    with f:
        locked = False
        try:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            locked = True
        except (ImportError, OSError):
            pass
        try:
            f.seek(0)
            f.truncate()
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
        finally:
            if locked:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class ProjectError(ValueError):
    pass


class Project:
    def __init__(self, data: dict, path: str | None = None):
        if data.get("format") != FORMAT:
            raise ProjectError(f"Not a {FORMAT} file (format={data.get('format')!r})")
        self.data = data
        self.path = path
        self.modified = False

    # ── lifecycle ──────────────────────────────────────────────────

    @classmethod
    def new(cls, name: str, base_script: str = "", source: str = "empty") -> "Project":
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        return cls({
            "format": FORMAT,
            "name": name,
            "created": now,
            "source": source,
            "base_script": base_script,
            "changes": {},
            "undo": [],
            "redo": [],
        })

    @classmethod
    def open(cls, path: str) -> "Project":
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError as exc:
            raise ProjectError(f"Project file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ProjectError(f"Project file is not valid JSON: {path} ({exc})") from exc
        return cls(data, path)

    def save(self, path: str | None = None) -> str:
        target = path or self.path
        if not target:
            raise ProjectError("No project path; pass -o/--output")
        _locked_save_json(target, self.data)
        self.path = target
        self.modified = False
        return target

    # ── reads ──────────────────────────────────────────────────────

    @property
    def script(self) -> ConfigScript:
        return parse_script(self.data["base_script"])

    @property
    def changes(self) -> dict[str, dict[str, str | None]]:
        return self.data["changes"]

    def change_list(self) -> list[dict]:
        base = self.script.settings()
        rows = []
        for scope, kv in self.changes.items():
            for name, value in kv.items():
                rows.append({
                    "scope": scope, "name": name,
                    "base": base.get(scope, {}).get(name),
                    "value": value, "action": "unset" if value is None else "set",
                })
        return rows

    def effective(self) -> dict[str, dict[str, str]]:
        merged = copy.deepcopy(self.script.settings())
        for scope, kv in self.changes.items():
            for name, value in kv.items():
                if value is None:
                    merged.get(scope, {}).pop(name, None)
                else:
                    merged.setdefault(scope, {})[name] = value
        return {s: kv for s, kv in merged.items() if kv}

    def info(self) -> dict:
        script = self.script
        settings = script.settings()
        return {
            "name": self.data["name"],
            "path": self.path,
            "source": self.data["source"],
            "created": self.data["created"],
            "firmware": script.version(),
            "scopes": script.scopes(),
            "base_settings": sum(len(v) for v in settings.values()),
            "other_lines": sum(1 for _, l in script.lines if not l.startswith("set ")),
            "pending_changes": len(self.change_list()),
            "undo_depth": len(self.data["undo"]),
            "redo_depth": len(self.data["redo"]),
        }

    def render(self) -> str:
        note = f"edited with cli-anything-betaflight, project '{self.data['name']}'"
        return render_script(self.script, self.changes, version_note=note)

    # ── mutations (undoable) ───────────────────────────────────────

    def _snapshot(self, label: str) -> None:
        self.data["undo"].append({"label": label, **self._state()})
        del self.data["undo"][:-MAX_HISTORY]
        self.data["redo"] = []
        self.modified = True

    def _state(self) -> dict:
        return {
            "changes": copy.deepcopy(self.changes),
            "base_script": self.data["base_script"],
            "source": self.data["source"],
        }

    def _restore(self, entry: dict) -> None:
        for key in ("changes", "base_script", "source"):
            self.data[key] = entry[key]
        self.modified = True

    def set(self, name: str, value: str, kind: str = "master", index: int | None = None) -> dict:
        scope = scope_key(kind, index)
        name, value = name.strip(), str(value).strip()
        if not name or " " in name or "=" in name:
            raise ProjectError(f"Bad parameter name '{name}'")
        if value == "":
            raise ProjectError("Empty value; use 'unset' to drop a setting")
        self._snapshot(f"set {scope}: {name} = {value}")
        self.changes.setdefault(scope, {})[name] = value
        return {"scope": scope, "name": name, "value": value}

    def unset(self, name: str, kind: str = "master", index: int | None = None) -> dict:
        """Drop a pending change, or (if none) remove the base script's set line."""
        scope = scope_key(kind, index)
        pending = self.changes.get(scope, {})
        in_base = name in self.script.settings().get(scope, {})
        if name not in pending and not in_base:
            raise ProjectError(f"'{name}' is neither changed nor set in {scope}")
        self._snapshot(f"unset {scope}: {name}")
        pending = self.changes.setdefault(scope, {})
        if name in pending and pending[name] is not None:
            del pending[name]
            action = "reverted"
        else:
            pending[name] = None
            action = "removed from script"
        if not pending:
            self.changes.pop(scope, None)
        return {"scope": scope, "name": name, "action": action}

    def clear(self) -> int:
        n = len(self.change_list())
        if n:
            self._snapshot("clear changes")
            self.data["changes"] = {}
        return n

    def rebase(self, base_script: str, source: str) -> None:
        """Replace the base script (e.g. after applying); keeps history."""
        self._snapshot(f"rebase on {source}")
        self.data["base_script"] = base_script
        self.data["source"] = source
        self.data["changes"] = {}

    def undo(self) -> str:
        if not self.data["undo"]:
            raise ProjectError("Nothing to undo")
        entry = self.data["undo"].pop()
        self.data["redo"].append({"label": entry["label"], **self._state()})
        self._restore(entry)
        return entry["label"]

    def redo(self) -> str:
        if not self.data["redo"]:
            raise ProjectError("Nothing to redo")
        entry = self.data["redo"].pop()
        self.data["undo"].append({"label": entry["label"], **self._state()})
        self._restore(entry)
        return entry["label"]

    def history(self) -> list[str]:
        return [e["label"] for e in self.data["undo"]]
