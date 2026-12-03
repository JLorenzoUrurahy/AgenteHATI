"""Unit tests: synthetic Betaflight CLI text, no FC or SITL needed."""

import json
import os

import pytest

from cli_anything.betaflight.core.params import (
    Param, parse_get, parse_script, render_script, scope_key,
)
from cli_anything.betaflight.core.project import Project, ProjectError, _locked_save_json
from cli_anything.betaflight.utils import betaflight_backend as backend

GET_MANY = """gyro_lpf1_type = PT1
Allowed values: PT1, BIQUAD, PT2, PT3

gyro_lpf1_static_hz = 250
Allowed range: 0 - 1000

craft_name = HATI
String length: 1 - 16
Default value: -
"""

DIFF = """# version
# Betaflight / SITL (SITL) 2027.6.0 Dec  3 2026 / 11:05:37 (43be03a89) MSP API: 1.49
# config reset: EMPTY

# start the command batch
batch start

# reset configuration to default settings
defaults nosave

# feature
feature -TELEMETRY

# master
set craft_name = HATI
set motor_pwm_protocol = DSHOT300

profile 0

# profile 0
set p_roll = 55

profile 1

# restore original profile selection
profile 0

rateprofile 0

# rateprofile 0
set roll_rc_rate = 110

# restore original rateprofile selection
rateprofile 0

# save configuration
save
"""


# ── params: get replies ──────────────────────────────────────────────


def test_parse_get_many_kinds():
    ps = {p.name: p for p in parse_get(GET_MANY)}
    assert ps["gyro_lpf1_type"].kind == "lookup"
    assert ps["gyro_lpf1_type"].allowed == ["PT1", "BIQUAD", "PT2", "PT3"]
    assert ps["gyro_lpf1_static_hz"].kind == "range"
    assert (ps["gyro_lpf1_static_hz"].min, ps["gyro_lpf1_static_hz"].max) == (0, 1000)
    assert ps["craft_name"].kind == "string"
    assert ps["craft_name"].length == (1, 16)
    assert ps["craft_name"].default == "-"


def test_parse_get_profile_scope():
    (p,) = parse_get("p_roll = 70\nprofile 2\nAllowed range: 0 - 250\nDefault value: 45")
    assert p.scope == "profile 2"
    assert p.value == "70" and p.default == "45"


def test_parse_get_array_and_empty():
    (p,) = parse_get("osd_profile_name = -,-,-\nArray length: 3")
    assert p.kind == "array"
    assert parse_get("") == []


def test_param_to_dict_is_json():
    (p,) = parse_get("craft_name = X\nString length: 1 - 16")
    assert json.loads(json.dumps(p.to_dict()))["length"] == [1, 16]


@pytest.mark.parametrize("value,ok", [("0", True), ("1000", True), ("1001", False),
                                      ("-1", False), ("abc", False), ("250.5", True)])
def test_range_check(value, ok):
    p = Param("gyro_lpf1_static_hz", "250", kind="range", min=0, max=1000)
    assert (p.check(value) is None) == ok


def test_lookup_check_case_insensitive():
    p = Param("motor_pwm_protocol", "PWM", kind="lookup", allowed=["PWM", "DSHOT600"])
    assert p.check("dshot600") is None
    assert "not one of" in p.check("DSHOT9000")


def test_string_length_check():
    p = Param("craft_name", "-", kind="string", length=(1, 16))
    assert p.check("HATI") is None
    assert p.check("x" * 17) is not None


def test_scope_key():
    assert scope_key("master") == "master"
    assert scope_key("profile", 2) == "profile 2"
    assert scope_key("rateprofile", 0) == "rateprofile 0"
    with pytest.raises(ValueError):
        scope_key("profile")
    with pytest.raises(ValueError):
        scope_key("mixerprofile", 1)


# ── params: scripts ──────────────────────────────────────────────────


def test_parse_script_structure():
    s = parse_script(DIFF)
    assert s.version().startswith("Betaflight / SITL")
    assert s.settings() == {
        "master": {"craft_name": "HATI", "motor_pwm_protocol": "DSHOT300"},
        "profile 0": {"p_roll": "55"},
        "rateprofile 0": {"roll_rc_rate": "110"},
    }
    raw = [line for _, line in s.lines]
    assert "defaults nosave" in raw and "feature -TELEMETRY" in raw
    assert "batch start" not in raw and "save" not in raw


def test_parse_script_crlf():
    s = parse_script(DIFF.replace("\n", "\r\n"))
    assert s.settings()["profile 0"]["p_roll"] == "55"


def test_render_no_changes_keeps_lines():
    s = parse_script(DIFF)
    out = render_script(s, {})
    body = [l for l in out.splitlines() if l and not l.startswith("#")]
    assert body[0] == "batch start" and body[-1] == "batch end"
    assert body[1:-1] == [line for _, line in s.lines]


def test_render_replace_in_place():
    out = render_script(parse_script(DIFF), {"profile 0": {"p_roll": "60"}})
    lines = out.splitlines()
    assert "set p_roll = 60" in lines and "set p_roll = 55" not in lines
    assert lines.index("set p_roll = 60") > lines.index("profile 0")
    assert lines.index("set p_roll = 60") < lines.index("profile 1")


def test_render_unset_drops_line():
    out = render_script(parse_script(DIFF), {"master": {"motor_pwm_protocol": None}})
    assert "motor_pwm_protocol" not in out


def test_render_new_scoped_settings_restore_selection():
    out = render_script(parse_script(DIFF), {
        "profile 2": {"p_roll": "70"},
        "master": {"gyro_lpf1_static_hz": "300"},
    }).splitlines()
    tail = out[out.index("# changes made with cli-anything-betaflight"):]
    assert tail[1] == "set gyro_lpf1_static_hz = 300"
    assert tail[2:4] == ["profile 2", "set p_roll = 70"]
    restore = tail[tail.index("# restore the profile selection of the base script") + 1:]
    assert restore[:2] == ["profile 0", "rateprofile 0"]
    assert out[-1] == "batch end"


def test_render_master_only_needs_no_restore():
    out = render_script(parse_script(DIFF), {"master": {"name_new": "1"}})
    assert "# restore the profile selection" not in out


# ── project ──────────────────────────────────────────────────────────


@pytest.fixture
def proj(tmp_path):
    p = Project.new("quad", DIFF, source="test")
    p.save(str(tmp_path / "quad.json"))
    return p


def test_project_roundtrip(proj):
    again = Project.open(proj.path)
    assert again.info()["base_settings"] == 4
    assert again.info()["firmware"].startswith("Betaflight")


def test_project_open_errors(tmp_path):
    with pytest.raises(ProjectError):
        Project.open(str(tmp_path / "missing.json"))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ProjectError):
        Project.open(str(bad))
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"format": "something-else"}))
    with pytest.raises(ProjectError):
        Project.open(str(other))


def test_project_set_and_changes(proj):
    proj.set("p_roll", "60", "profile", 0)
    proj.set("gyro_lpf1_static_hz", "300")
    rows = {r["name"]: r for r in proj.change_list()}
    assert rows["p_roll"]["base"] == "55" and rows["p_roll"]["value"] == "60"
    assert rows["gyro_lpf1_static_hz"]["base"] is None


@pytest.mark.parametrize("name,value", [("", "1"), ("a b", "1"), ("a=b", "1"), ("ok", "")])
def test_project_set_rejects_bad_input(proj, name, value):
    with pytest.raises(ProjectError):
        proj.set(name, value)


def test_project_unset_pending_vs_base(proj):
    proj.set("p_roll", "60", "profile", 0)
    assert proj.unset("p_roll", "profile", 0)["action"] == "reverted"
    assert proj.change_list() == []
    assert proj.unset("craft_name")["action"] == "removed from script"
    assert "craft_name" not in proj.effective()["master"]
    with pytest.raises(ProjectError):
        proj.unset("not_there")


def test_project_undo_redo(proj):
    proj.set("p_roll", "60", "profile", 0)
    proj.set("p_roll", "65", "profile", 0)
    assert proj.effective()["profile 0"]["p_roll"] == "65"
    proj.undo()
    assert proj.effective()["profile 0"]["p_roll"] == "60"
    proj.redo()
    assert proj.effective()["profile 0"]["p_roll"] == "65"
    proj.undo()
    proj.set("craft_name", "NEW")
    with pytest.raises(ProjectError):
        proj.redo()
    proj.undo()
    proj.undo()
    with pytest.raises(ProjectError):
        proj.undo()


def test_project_rebase_is_undoable(proj):
    proj.set("p_roll", "60", "profile", 0)
    proj.rebase("set craft_name = OTHER\n", source="fc")
    assert proj.change_list() == []
    assert proj.effective() == {"master": {"craft_name": "OTHER"}}
    proj.undo()
    assert proj.effective()["profile 0"]["p_roll"] == "60"
    assert proj.data["source"] == "test"


def test_project_clear(proj):
    proj.set("a", "1")
    proj.set("b", "2")
    assert proj.clear() == 2
    assert proj.change_list() == []
    proj.undo()
    assert len(proj.change_list()) == 2


def test_project_render_contains_change(proj):
    proj.set("p_roll", "61", "profile", 0)
    assert "set p_roll = 61" in proj.render()


def test_locked_save_json_truncates(tmp_path):
    path = str(tmp_path / "s.json")
    _locked_save_json(path, {"x": "a" * 1000})
    _locked_save_json(path, {"x": 1})
    with open(path) as f:
        assert json.load(f) == {"x": 1}


# ── backend helpers ──────────────────────────────────────────────────


def test_first_error_line():
    out = "set x = 1\n###ERROR IN set: INVALID NAME: x###\n"
    assert backend.first_error_line(out) == "ERROR IN set: INVALID NAME: x"


def test_bad_tcp_url():
    with pytest.raises(backend.BackendError):
        backend.open_transport("tcp://nohostport")


def test_find_sitl_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("BETAFLIGHT_SITL", str(tmp_path / "nope"))
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(backend.BackendError) as exc:
        backend.find_sitl()
    assert "make TARGET=SITL" in str(exc.value)
