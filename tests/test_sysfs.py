from pathlib import Path

from conftest import make_battery, make_supply

from chargecontrol import sysfs


def test_discover_only_system_batteries(supply_root: Path):
    batteries = sysfs.discover(supply_root)
    assert [b.name for b in batteries] == ["BAT0"]
    battery = batteries[0]
    assert (battery.start, battery.end) == (80, 90)
    assert battery.behaviours == ("auto", "inhibit-charge", "force-discharge")
    assert battery.behaviour == "auto"
    assert (battery.capacity, battery.status) == (78, "Discharging")
    assert battery.has_start and battery.has_limits


def test_health_from_energy(supply_root: Path):
    health = sysfs.discover(supply_root)[0].health
    assert (health.full, health.design, health.unit) == (57.84, 58.0, "Wh")
    assert round(health.percent, 1) == 99.7
    assert (health.cycles, health.technology) == (19, "Li-poly")
    assert (health.manufacturer, health.model) == ("ACME", "X1")


def test_health_from_charge_and_unknown_cycles(tmp_path: Path):
    root = make_supply(
        tmp_path,
        "BAT1",
        {
            "type": "Battery",
            "charge_full": "4000000",
            "charge_full_design": "5000000",
            "cycle_count": "0",
        },
    )
    battery = sysfs.read_battery(root / "BAT1")
    assert battery.health.unit == "Ah"
    assert battery.health.percent == 80
    assert battery.health.cycles is None
    assert not battery.has_limits and not battery.has_start
    assert battery.behaviours == () and battery.behaviour is None


def test_end_only_battery(tmp_path: Path):
    root = make_battery(tmp_path, start=None, behaviour=None)
    battery = sysfs.read_battery(root / "BAT0")
    assert battery.end == 90 and not battery.has_start


def test_missing_root(tmp_path: Path):
    assert sysfs.discover(tmp_path / "nope") == []
