"""End-to-end tests against the real Betaflight firmware (SITL build).

Requires betaflight_SITL.elf ($BETAFLIGHT_SITL or 'betaflight_SITL' on PATH) and a free
TCP port 5761. No skipping: a missing binary is a failure.
"""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys

import pytest

from cli_anything.betaflight.core import fc
from cli_anything.betaflight.core.params import parse_script
from cli_anything.betaflight.core.project import Project
from cli_anything.betaflight.utils import betaflight_backend as backend

PORT = backend.DEFAULT_PORT


def _resolve_cli(name):
    """Resolve installed CLI command; falls back to python -m for dev.

    Set env CLI_ANYTHING_FORCE_INSTALLED=1 to require the installed command.
    """
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        print(f"[_resolve_cli] Using installed command: {path}")
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    module = name.replace("cli-anything-", "cli_anything.") + "." + name.split("-")[-1] + "_cli"
    print(f"[_resolve_cli] Falling back to: {sys.executable} -m {module}")
    return [sys.executable, "-m", module]


def _port_free():
    try:
        socket.create_connection(("127.0.0.1", 5761), timeout=0.3).close()
        return False
    except OSError:
        return True


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


@pytest.fixture
def sitl(tmp_path):
    """A fresh SITL (factory defaults) in its own workdir; stopped afterwards."""
    assert _port_free(), "TCP 5761 is busy: stop the other SITL first"
    workdir = str(tmp_path / "sitl")
    info = backend.sitl_start(workdir)
    print(f"\n  SITL pid {info.pid}, workdir {workdir}")
    link = fc.Link(port=PORT, sitl_workdir=workdir, sitl_binary=info.binary)
    yield link
    backend.sitl_stop(workdir)


def eeprom(link):
    return os.path.join(link.sitl_workdir, "eeprom.bin")


# ── core API against the real firmware ───────────────────────────────


class TestLiveParams:
    def test_get_metadata_from_firmware(self, sitl):
        p = fc.get(sitl, "gyro_lpf1_static_hz")
        assert p.kind == "range" and (p.min, p.max) == (0, 1000)
        m = fc.get(sitl, "motor_pwm_protocol")
        assert m.kind == "lookup" and "DSHOT600" in m.allowed

    def test_profile_scoped_get(self, sitl):
        p = fc.get(sitl, "p_roll", "profile", 2)
        assert p.scope == "profile 2"
        assert fc.info(sitl)["selected"]["profile"] == 0   # selection restored

    def test_find(self, sitl):
        names = {p.name for p in fc.find(sitl, "gyro_lpf1")}
        assert {"gyro_lpf1_type", "gyro_lpf1_static_hz"} <= names

    def test_set_save_survives_reboot(self, sitl):
        before = os.path.getsize(eeprom(sitl)) if os.path.exists(eeprom(sitl)) else 0
        r = fc.set_live(sitl, "craft_name", "HATI", save=True)
        assert r["saved"] and r["verified"]
        assert os.path.getsize(eeprom(sitl)) == 32768 and before in (0, 32768)
        assert fc.get(sitl, "craft_name").value == "HATI"
        print(f"\n  eeprom: {eeprom(sitl)} ({os.path.getsize(eeprom(sitl)):,} bytes)")

    def test_unsaved_set_is_discarded(self, sitl):
        fc.set_live(sitl, "p_pitch", "77")
        assert fc.get(sitl, "p_pitch").value == "77"
        fc.discard(sitl)
        assert fc.get(sitl, "p_pitch").value == "47"

    def test_unknown_param(self, sitl):
        with pytest.raises(backend.BackendError):
            fc.get(sitl, "no_such_param")


class TestBackups:
    def test_diff_and_dump(self, sitl, tmp_path):
        fc.set_live(sitl, "p_roll", "55", "profile", 0, save=True)
        diff = fc.pull(sitl)
        dump = fc.pull(sitl, dump=True)
        d, full = parse_script(diff), parse_script(dump)
        assert d.version().startswith("Betaflight / SITL")
        assert d.settings()["profile 0"]["p_roll"] == "55"
        n_set = sum(len(v) for v in full.settings().values())
        assert n_set > 500
        path = tmp_path / "dump.txt"
        path.write_text(dump)
        print(f"\n  dump: {path} ({path.stat().st_size:,} bytes, {n_set} set lines)")

    def test_bad_restore_saves_nothing(self, sitl, tmp_path):
        fc.set_live(sitl, "craft_name", "BASE", save=True)
        digest = _sha(eeprom(sitl))
        bad = "set p_roll = 99\nset vbat_scale = 9999\nset bogus_param = 1\n"
        with pytest.raises(fc.ApplyError) as exc:
            fc.apply_script(sitl, bad)
        assert [e["line"] for e in exc.value.errors] == ["set vbat_scale = 9999",
                                                         "set bogus_param = 1"]
        assert _sha(eeprom(sitl)) == digest
        assert fc.get(sitl, "p_roll", "profile", 0).value == "45"

    def test_backup_wreck_restore(self, sitl, tmp_path):
        fc.set_live(sitl, "craft_name", "GOOD", save=True)
        good = fc.pull(sitl)
        fc.set_live(sitl, "craft_name", "WRECKED")
        fc.set_live(sitl, "motor_pwm_protocol", "DSHOT150", save=True)
        r = fc.apply_script(sitl, good)
        assert r["saved"] and r["verified"]
        assert fc.get(sitl, "craft_name").value == "GOOD"
        assert fc.get(sitl, "motor_pwm_protocol").value == "PWM"


class TestProjectWorkflow:
    def test_tune_new_quad(self, sitl, tmp_path):
        proj = Project.new("quad", fc.pull(sitl), source=PORT)
        proj.save(str(tmp_path / "quad.json"))
        proj.set("p_roll", "58", "profile", 0)
        proj.set("roll_rc_rate", "120", "rateprofile", 0)
        proj.set("gyro_lpf1_static_hz", "2000")
        issues = fc.validate(sitl, proj.change_list())
        assert [i["name"] for i in issues] == ["gyro_lpf1_static_hz"]
        proj.undo()
        assert fc.validate(sitl, proj.change_list()) == []
        r = fc.apply_script(sitl, proj.render())
        assert r["verified"], r["mismatches"]
        assert fc.get(sitl, "p_roll", "profile", 0).value == "58"
        assert fc.get(sitl, "roll_rc_rate", "rateprofile", 0).value == "120"

    def test_second_profile_untouched_first(self, sitl):
        proj = Project.new("p2", fc.pull(sitl), source=PORT)
        proj.set("p_roll", "70", "profile", 2)
        fc.apply_script(sitl, proj.render())
        assert fc.get(sitl, "p_roll", "profile", 2).value == "70"
        assert fc.get(sitl, "p_roll", "profile", 0).value == "45"
        assert fc.info(sitl)["selected"]["profile"] == 0

    def test_validate_catches_lookup_and_name(self, sitl):
        proj = Project.new("v", fc.pull(sitl), source=PORT)
        proj.set("motor_pwm_protocol", "DSHOT9000")
        proj.set("not_a_param", "1")
        problems = {i["name"]: i["problem"] for i in fc.validate(sitl, proj.change_list())}
        assert "not one of" in problems["motor_pwm_protocol"]
        assert "unknown parameter" in problems["not_a_param"]


# ── installed command, as an agent would use it ──────────────────────


class TestCLISubprocess:
    CLI_BASE = _resolve_cli("cli-anything-betaflight")

    def _run(self, args, check=True):
        return subprocess.run(self.CLI_BASE + args, capture_output=True, text=True, check=check)

    def test_help(self):
        r = self._run(["--help"])
        assert r.returncode == 0 and "Betaflight" in r.stdout

    def test_sitl_lifecycle(self, tmp_path):
        assert _port_free()
        d = str(tmp_path / "sitl")
        start = json.loads(self._run(["--json", "--sitl-dir", d, "sitl", "start"]).stdout)
        try:
            assert start["ok"] and start["port"] == PORT
            status = json.loads(self._run(["--json", "--sitl-dir", d, "sitl", "status"]).stdout)
            assert status["running"]
            info = json.loads(self._run(["--json", "fc", "info"]).stdout)
            assert info["firmware"].startswith("Betaflight")
        finally:
            self._run(["--sitl-dir", d, "sitl", "stop"])
        assert not json.loads(self._run(["--json", "--sitl-dir", d, "sitl", "status"]).stdout)["running"]

    def test_full_project_workflow(self, sitl, tmp_path):
        base = ["--json", "--sitl-dir", sitl.sitl_workdir]
        pj = str(tmp_path / "quad.json")
        new = json.loads(self._run(base + ["project", "new", "-o", pj, "--pull"]).stdout)
        assert new["ok"] and os.path.exists(pj)
        P = base + ["--project", pj]
        self._run(P + ["project", "set", "p_yaw", "50", "--profile", "0"])
        self._run(P + ["project", "set", "motor_pwm_protocol", "DSHOT600"])
        self._run(P + ["project", "set", "vbat_scale", "9999"])
        bad = self._run(P + ["project", "validate"], check=False)
        assert bad.returncode == 1
        assert json.loads(bad.stdout)["issues"][0]["name"] == "vbat_scale"
        undo = json.loads(self._run(P + ["project", "undo"]).stdout)
        assert "vbat_scale" in undo["undone"]
        script = str(tmp_path / "out.txt")
        self._run(P + ["project", "export", "-o", script])
        assert "set motor_pwm_protocol = DSHOT600" in open(script).read()
        applied = json.loads(self._run(P + ["project", "apply"]).stdout)
        assert applied["saved"] and applied["verified"] and applied["rebased"]
        assert json.loads(self._run(P + ["project", "changes"]).stdout) == []
        got = json.loads(self._run(base + ["param", "get", "p_yaw", "--profile", "0"]).stdout)
        assert got["value"] == "50"
        print(f"\n  project: {pj}\n  script: {script}")

    def test_dry_run_does_not_save_project(self, tmp_path):
        pj = str(tmp_path / "p.json")
        self._run(["--json", "project", "new", "-o", pj])
        before = open(pj).read()
        r = json.loads(self._run(["--json", "--dry-run", "--project", pj,
                                  "project", "set", "p_roll", "60", "--profile", "0"]).stdout)
        assert r["saved"] is False
        assert open(pj).read() == before

    def test_backup_pull_and_bad_restore(self, sitl, tmp_path):
        base = ["--json", "--sitl-dir", sitl.sitl_workdir]
        out = str(tmp_path / "backup.txt")
        r = json.loads(self._run(base + ["backup", "pull", "-o", out]).stdout)
        assert r["lines"] > 10 and open(out).read().startswith("# version")
        bad = tmp_path / "bad.txt"
        bad.write_text("set bogus_param = 1\n")
        res = self._run(base + ["backup", "restore", str(bad)], check=False)
        assert res.returncode == 1
        assert json.loads(res.stdout)["rejected"][0]["line"] == "set bogus_param = 1"

    def test_live_param_set_save(self, sitl):
        base = ["--json", "--sitl-dir", sitl.sitl_workdir]
        r = json.loads(self._run(base + ["param", "set", "craft_name", "AGENT", "--save"]).stdout)
        assert r["saved"] and r["verified"] and r["new"] == "AGENT"

    def test_error_json(self, sitl):
        r = self._run(["--json", "param", "get", "nope"], check=False)
        assert r.returncode == 1
        assert json.loads(r.stdout)["ok"] is False
