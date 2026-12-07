import dataclasses
from pathlib import Path

import pytest

from chargecontrol import limits, sysfs
from chargecontrol.limits import PRESETS


@pytest.fixture
def battery(supply_root: Path) -> sysfs.Battery:
    return sysfs.discover(supply_root)[0]


@pytest.mark.parametrize(
    ("start", "end", "text"),
    [
        (75, 80, "Charging stops at 80 % and starts again below 75 %."),
        (0, 80, "Charging stops at 80 %."),
        (None, 80, "Charging stops at 80 %."),
        (0, 100, "No limit: the battery charges to 100 %."),
        (None, None, "This battery's driver doesn't offer a charge limit."),
    ],
)
def test_describe(battery, start, end, text):
    battery = dataclasses.replace(battery, start=start, end=end)
    assert limits.describe(battery) == f"{text} Now 78 %, discharging."


def test_describe_without_capacity(battery):
    battery = dataclasses.replace(battery, capacity=None)
    assert limits.describe(battery) == "Charging stops at 90 % and starts again below 80 %."


def test_presets():
    assert limits.matching_preset(75, 80, True).label == "Balanced"
    assert limits.matching_preset(None, 80, False).label == "Balanced"
    assert limits.matching_preset(80, 90, True) is None
    assert limits.preset_values(PRESETS[0], has_start=False) == (None, PRESETS[0].end)
    for preset in PRESETS:
        assert limits.validation_error(preset.start, preset.end) is None


def test_validation():
    assert limits.validation_error(80, 80) == "Start must be below stop."
    assert limits.validation_error(None, 80) is None


def test_behaviour_labels():
    assert limits.behaviour_label("auto") == "Normal"
    assert limits.behaviour_label("something-new") == "something-new"


def test_health_rows(battery):
    assert limits.health_rows(battery) == [
        ("Capacity", "100 % of design (57.8 of 58.0 Wh)"),
        ("Charge cycles", "19"),
        ("Chemistry", "Li-poly"),
    ]
    empty = dataclasses.replace(
        battery,
        health=sysfs.Health(None, None, "Wh", None, "", "", ""),
    )
    assert limits.health_rows(empty) == []
