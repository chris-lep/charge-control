import io
import json
import shlex
import subprocess
from pathlib import Path

import pytest
from conftest import make_battery, read

from chargecontrol import helper
from chargecontrol.helper import (
    END,
    START,
    UNIT_NAME,
    Config,
    Limits,
    RequestError,
    limit_writes,
    parse_unit,
    render_unit,
)


def config(supply_root: Path, unit_dir: Path | None = None, systemctl: Path | None = None):
    return Config(supply_root, unit_dir or Path("/nonexistent"), str(systemctl or "false"))


def request(cfg: Config, **fields) -> dict:
    return helper.handle(cfg, {"id": 7, **fields})


@pytest.mark.parametrize(
    ("current_end", "limits", "expected"),
    [
        (90, Limits(75, 80), [(START, 75), (END, 80)]),  # lower both
        (60, Limits(75, 80), [(END, 80), (START, 75)]),  # new start above old stop
        (80, Limits(78, 90), [(END, 90), (START, 78)]),  # stop goes up: stop first
        (80, Limits(50, 80), [(START, 50), (END, 80)]),  # stop stays
        (100, Limits(None, 80), [(END, 80)]),  # end-only driver
    ],
)
def test_limit_writes_order(current_end, limits, expected):
    assert limit_writes(current_end, limits) == expected


def test_set_limits_writes_both(supply_root: Path):
    reply = request(config(supply_root), op="set_limits", battery="BAT0", start=50, end=60)
    assert reply == {"id": 7, "ok": True}
    assert read(supply_root, "BAT0", START) == "50"
    assert read(supply_root, "BAT0", END) == "60"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"battery": "../etc", "start": 50, "end": 60}, "invalid battery name"),
        ({"battery": "BAT9", "start": 50, "end": 60}, "no such battery"),
        ({"battery": "AC", "start": 50, "end": 60}, "not a battery"),
        ({"battery": "BAT0", "start": 60, "end": 60}, "must be below"),
        ({"battery": "BAT0", "start": 50, "end": 101}, "from 1 to 100"),
        ({"battery": "BAT0", "start": -1, "end": 60}, "from 0 to 99"),
        ({"battery": "BAT0", "start": "50", "end": 60}, "whole number"),
        ({"battery": "BAT0", "start": True, "end": 60}, "whole number"),
        ({"battery": "BAT0", "start": 50}, "missing field"),
    ],
)
def test_set_limits_rejects(supply_root: Path, fields, message):
    reply = request(config(supply_root), op="set_limits", **fields)
    assert reply["ok"] is False
    assert message in reply["error"]
    assert read(supply_root, "BAT0", END) == "90"


def test_rejected_second_write_undoes_the_first(supply_root: Path, reject_writes):
    cfg = config(supply_root)
    reject_writes((END, "60"), (START, "85"))
    for start, end in [(50, 60), (85, 95)]:  # start first, then stop first
        reply = request(cfg, op="set_limits", battery="BAT0", start=start, end=end)
        assert "Invalid argument" in reply["error"]
        assert (read(supply_root, "BAT0", START), read(supply_root, "BAT0", END)) == ("80", "90")


def test_failed_undo_is_reported(supply_root: Path, reject_writes):
    reject_writes((END, "60"), (START, "80"))
    reply = request(config(supply_root), op="set_limits", battery="BAT0", start=50, end=60)
    assert "undoing the change failed too" in reply["error"]


def test_set_limits_start_on_end_only_driver(tmp_path: Path):
    root = make_battery(tmp_path, start=None)
    reply = request(config(root), op="set_limits", battery="BAT0", start=50, end=60)
    assert "has no charge_control_start_threshold" in reply["error"]
    assert request(config(root), op="set_limits", battery="BAT0", start=None, end=60)["ok"]
    assert read(root, "BAT0", END) == "60"


def test_symlinked_attribute_is_refused(tmp_path: Path):
    root = make_battery(tmp_path)
    target = root / "BAT0" / END
    target.unlink()
    target.symlink_to(tmp_path / "elsewhere")
    reply = request(config(root), op="set_limits", battery="BAT0", start=None, end=60)
    assert "not a writable file" in reply["error"]
    assert not (tmp_path / "elsewhere").exists()


def test_set_behaviour(supply_root: Path):
    cfg = config(supply_root)
    assert request(cfg, op="set_behaviour", battery="BAT0", value="inhibit-charge")["ok"]
    assert read(supply_root, "BAT0", "charge_behaviour") == "inhibit-charge"
    reply = request(cfg, op="set_behaviour", battery="BAT0", value="explode")
    assert "is not one of" in reply["error"]


def test_unknown_op_and_bad_request(supply_root: Path):
    assert "unknown operation" in request(config(supply_root), op="rm")["error"]
    assert helper.handle(config(supply_root), [1, 2])["error"] == "request must be a JSON object"


def test_render_and_parse_round_trip(tmp_path: Path):
    saved = {"BAT0": Limits(75, 80), "BAT1": Limits(None, 60)}
    unit = render_unit(tmp_path, saved, behaviour={"BAT0"})
    assert parse_unit(unit) == saved
    assert "[Install]\nWantedBy=multi-user.target" in unit
    assert "$" not in unit and "%" not in unit  # nothing systemd would expand


def test_rendered_unit_applies_limits(tmp_path: Path):
    """Run the unit's ExecStart lines as systemd would, against a fake battery."""
    root = make_battery(tmp_path, start=40, end=50, behaviour="auto [force-discharge]")
    unit = render_unit(root, {"BAT0": Limits(75, 80)}, behaviour={"BAT0"})
    commands = [
        line.removeprefix("ExecStart=").removeprefix("-")
        for line in unit.splitlines()
        if "ExecStart" in line
    ]
    assert len(commands) == 5
    writes = []
    for command in commands:
        argv = shlex.split(command)
        writes.append(argv[2])
        subprocess.run(argv, check=True)
    assert writes[0].startswith("echo 100 >")  # raise the stop first
    assert read(root, "BAT0", START) == "75"
    assert read(root, "BAT0", END) == "80"
    assert read(root, "BAT0", "charge_behaviour") == "auto"


def run_unit(unit: str) -> bool:
    """Run ExecStart lines like systemd: stop at a failure, unless marked with "-"."""
    for line in unit.splitlines():
        if line.startswith("ExecStart="):
            command = line.removeprefix("ExecStart=")
            result = subprocess.run(shlex.split(command.removeprefix("-")), capture_output=True)
            if result.returncode != 0 and not command.startswith("-"):
                return False
    return True


def test_rendered_unit_goes_on_without_a_missing_battery(tmp_path: Path):
    root = make_battery(tmp_path, "BAT1")
    unit = render_unit(root, {"BAT0": Limits(75, 80), "BAT1": Limits(50, 60)}, {"BAT0", "BAT1"})
    assert run_unit(unit) is False  # BAT0 is reported
    assert (read(root, "BAT1", START), read(root, "BAT1", END)) == ("50", "60")
    assert run_unit(render_unit(root, {"BAT1": Limits(50, 60)}, set())) is True


def test_rendered_unit_limits_even_if_the_start_fails(tmp_path: Path):
    root = make_battery(tmp_path, start=None)
    (root / "BAT0" / START).mkdir()  # can't be written, also not by root
    run_unit(render_unit(root, {"BAT0": Limits(75, 80)}, set()))
    assert read(root, "BAT0", END) == "80"


def test_persist_and_unpersist(supply_root: Path, unit_dir: Path, systemctl):
    script, log = systemctl
    cfg = config(supply_root, unit_dir, script)
    reply = request(cfg, op="persist", limits={"BAT0": {"start": 75, "end": 80}})
    assert reply == {"id": 7, "ok": True}
    unit = unit_dir / UNIT_NAME
    assert parse_unit(unit.read_text()) == {"BAT0": Limits(75, 80)}
    assert unit.stat().st_mode & 0o777 == 0o644
    assert "charge_behaviour" in unit.read_text()
    assert log.read_text().splitlines() == ["daemon-reload", f"enable {UNIT_NAME}"]

    log.unlink()
    assert request(cfg, op="unpersist")["ok"]
    assert not unit.exists()
    assert log.read_text().splitlines() == [f"disable {UNIT_NAME}", "daemon-reload"]

    log.unlink()
    assert request(cfg, op="unpersist")["ok"]  # nothing to do
    assert not log.exists()


def test_persist_keeps_the_entry_of_a_removed_battery(
    tmp_path: Path, supply_root: Path, unit_dir: Path, systemctl
):
    make_battery(tmp_path, "BAT1")
    cfg = config(supply_root, unit_dir, systemctl[0])
    bat1 = {"start": 75, "end": 80}
    assert request(cfg, op="persist", limits={"BAT0": {"start": 75, "end": 80}, "BAT1": bat1})["ok"]
    unit = unit_dir / UNIT_NAME
    bat1_lines = [line for line in unit.read_text().splitlines() if "BAT1" in line]
    assert any("charge_behaviour" in line for line in bat1_lines)

    (supply_root / "BAT1").unlink()
    limits = {"BAT0": {"start": 50, "end": 60}, "BAT1": bat1}
    assert request(cfg, op="persist", limits=limits)["ok"]
    assert parse_unit(unit.read_text()) == {"BAT0": Limits(50, 60), "BAT1": Limits(75, 80)}
    assert [line for line in unit.read_text().splitlines() if "BAT1" in line] == bat1_lines

    # Only what the unit already had: no new values for a battery that isn't there.
    limits["BAT1"] = {"start": 50, "end": 60}
    assert "no such battery" in request(cfg, op="persist", limits=limits)["error"]


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({}, "non-empty"),
        ({"BAT0": 80}, "must be an object"),
        ({"BAT0": {"start": 90, "end": 80}}, "must be below"),
        ({"../x": {"start": 75, "end": 80}}, "invalid battery name"),
    ],
)
def test_persist_rejects(supply_root: Path, unit_dir: Path, systemctl, limits, message):
    cfg = config(supply_root, unit_dir, systemctl[0])
    assert message in request(cfg, op="persist", limits=limits)["error"]
    assert not (unit_dir / UNIT_NAME).exists()


def test_persist_reports_systemctl_failure(supply_root: Path, unit_dir: Path):
    cfg = config(supply_root, unit_dir, Path("false"))
    reply = request(cfg, op="persist", limits={"BAT0": {"start": 75, "end": 80}})
    assert "false daemon-reload failed" in reply["error"]


def test_serve_protocol(supply_root: Path):
    stdin = io.StringIO('not json\n\n{"id": 1, "op": "rm"}\n')
    stdout = io.StringIO()
    helper.serve(config(supply_root), stdin, stdout)
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert replies[0] == {"ready": True}
    assert replies[1]["error"] == "malformed JSON"
    assert replies[2]["id"] == 1 and not replies[2]["ok"]


def test_check_limits_accepts_full_range():
    assert helper.check_limits(0, 100) == Limits(0, 100)
    with pytest.raises(RequestError):
        helper.check_limits(None, 0)
