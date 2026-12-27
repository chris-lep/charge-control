"""Fake /sys/class/power_supply and /etc trees for tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from chargecontrol import helper
from chargecontrol.helper import END, START, RequestError
from chargecontrol.privileged import HELPER_PATH, HelperClient, WriteError

THINKPAD_BEHAVIOURS = "[auto] inhibit-charge force-discharge"


def make_supply(tmp_path: Path, name: str, attrs: dict[str, str]) -> Path:
    """Create a device directory plus a class symlink, like real sysfs does."""
    device = tmp_path / "devices" / name
    device.mkdir(parents=True)
    for attr, value in attrs.items():
        (device / attr).write_text(f"{value}\n")
    (device / "uevent").write_text("")
    (device / "power").mkdir()
    root = tmp_path / "power_supply"
    root.mkdir(exist_ok=True)
    (root / name).symlink_to(device)
    return root


def make_battery(
    tmp_path: Path,
    name: str = "BAT0",
    *,
    start: int | None = 80,
    end: int | None = 90,
    behaviour: str | None = THINKPAD_BEHAVIOURS,
    extra: dict[str, str] | None = None,
) -> Path:
    attrs = {
        "type": "Battery",
        "status": "Discharging",
        "capacity": "78",
        "energy_full": "57840000",
        "energy_full_design": "58000000",
        "cycle_count": "19",
        "technology": "Li-poly",
        "manufacturer": "ACME",
        "model_name": "X1",
    }
    if start is not None:
        attrs["charge_control_start_threshold"] = str(start)
    if end is not None:
        attrs["charge_control_end_threshold"] = str(end)
    if behaviour is not None:
        attrs["charge_behaviour"] = behaviour
    attrs.update(extra or {})
    return make_supply(tmp_path, name, attrs)


def read(root: Path, battery: str, attr: str) -> str:
    return (root / battery / attr).read_text().strip()


@pytest.fixture
def supply_root(tmp_path: Path) -> Path:
    make_supply(tmp_path, "AC", {"type": "Mains", "online": "1"})
    make_supply(
        tmp_path,
        "hidpp_battery_0",
        {"type": "Battery", "scope": "Device", "capacity": "50"},
    )
    return make_battery(tmp_path)


@pytest.fixture
def systemctl(tmp_path: Path) -> tuple[Path, Path]:
    """A fake systemctl that logs its arguments; returns (script, log)."""
    log = tmp_path / "systemctl.log"
    script = tmp_path / "systemctl"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    script.chmod(0o755)
    return script, log


@pytest.fixture
def unit_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "etc" / "systemd" / "system"
    directory.mkdir(parents=True)
    return directory


def helper_argv(supply_root: Path, unit_dir: Path, systemctl: Path) -> list[str]:
    return [
        sys.executable,
        "-I",
        str(HELPER_PATH),
        "--sysfs",
        str(supply_root),
        "--unit-dir",
        str(unit_dir),
        "--systemctl",
        str(systemctl),
    ]


class InProcessClient:
    """The helper without a process, so tests can replace how the driver reacts to writes."""

    def __init__(self, supply_root: Path, unit_dir: Path, systemctl: Path) -> None:
        self.config = helper.Config(supply_root, unit_dir, str(systemctl))

    def request(self, op: str, **fields) -> None:
        reply = helper.handle(self.config, {"id": 1, "op": op, **fields})
        if not reply["ok"]:
            raise WriteError(reply["error"])


@pytest.fixture
def dell_driver(monkeypatch):
    """Adjust thresholds like the kernel's dell-laptop driver instead of rejecting them."""
    write = helper.write_attr

    def write_adjusted(target: Path, value: str) -> None:
        if target.name == START:
            end = int((target.parent / END).read_text())
            value = str(min(max(int(value), 50), 95, end - 5))
        elif target.name == END:
            start = int((target.parent / START).read_text())
            value = str(max(min(max(int(value), 55), 100), start + 5))
        write(target, value)

    monkeypatch.setattr(helper, "write_attr", write_adjusted)


@pytest.fixture
def reject_writes(monkeypatch):
    """Call with (attribute, value) pairs that the driver should reject."""
    write = helper.write_attr
    rejected: set[tuple[str, str]] = set()

    def write_or_reject(target: Path, value: str) -> None:
        if (target.name, value) in rejected:
            raise RequestError(f"writing {value} to {target.name} failed: Invalid argument")
        write(target, value)

    monkeypatch.setattr(helper, "write_attr", write_or_reject)
    return lambda *pairs: rejected.update(pairs)


@pytest.fixture
def client(supply_root: Path, unit_dir: Path, systemctl):
    helper = HelperClient(helper_argv(supply_root, unit_dir, systemctl[0]))
    helper.start()
    yield helper
    helper.close()
