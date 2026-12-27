from pathlib import Path

import pytest
from conftest import InProcessClient, helper_argv, make_battery, read

from chargecontrol.helper import END, START, UNIT_NAME, Limits
from chargecontrol.limits import PRESETS
from chargecontrol.override import OverrideStore
from chargecontrol.privileged import HelperClient, WriteError
from chargecontrol.service import ChargeService


@pytest.fixture
def service(client: HelperClient, supply_root: Path, unit_dir: Path, tmp_path: Path):
    return ChargeService(
        client,
        OverrideStore(tmp_path / "cache"),
        root=supply_root,
        unit_dir=unit_dir,
        etc=tmp_path / "etc",
    )


@pytest.fixture
def in_process(supply_root: Path, unit_dir: Path, systemctl, tmp_path: Path):
    """A service whose driver can be replaced, see dell_driver in conftest."""
    client = InProcessClient(supply_root, unit_dir, systemctl[0])
    return ChargeService(client, OverrideStore(tmp_path / "cache"), supply_root, unit_dir)


def live(supply_root: Path) -> tuple[str, str]:
    return read(supply_root, "BAT0", START), read(supply_root, "BAT0", END)


def test_set_limits_without_keep_writes_no_unit(service, supply_root: Path, unit_dir: Path):
    service.set_limits("BAT0", 60, 70)
    assert live(supply_root) == ("60", "70")
    assert service.saved() == {}
    assert not (unit_dir / UNIT_NAME).exists()


def test_keep_after_reboot_follows_changes(service, supply_root: Path, systemctl):
    service.keep_after_reboot("BAT0", True)
    assert service.saved() == {"BAT0": Limits(80, 90)}
    service.apply_preset("BAT0", PRESETS[1])
    assert live(supply_root) == ("75", "80")
    assert service.saved() == {"BAT0": Limits(75, 80)}
    service.keep_after_reboot("BAT0", False)
    assert service.saved() == {}
    assert systemctl[1].read_text().splitlines()[-2:] == [f"disable {UNIT_NAME}", "daemon-reload"]


def test_full_charge_and_restore(service, supply_root: Path):
    # Fake sysfs doesn't re-render the brackets after a write; set the state directly.
    (supply_root / "BAT0" / "charge_behaviour").write_text("auto [inhibit-charge] force-discharge")
    service.full_charge("BAT0")
    assert live(supply_root) == ("0", "100")
    assert read(supply_root, "BAT0", "charge_behaviour") == "auto"
    battery = service.battery("BAT0")
    assert service.override(battery) == Limits(80, 90)
    assert service.intended(battery) == Limits(80, 90)

    service.full_charge("BAT0")  # already lifted: no change, original kept
    service.restore("BAT0")
    assert live(supply_root) == ("80", "90")
    assert service.override(service.battery("BAT0")) is None
    with pytest.raises(WriteError, match="no limits to restore"):
        service.restore("BAT0")


def test_keep_during_full_charge_saves_the_real_limits(service):
    service.full_charge("BAT0")
    service.keep_after_reboot("BAT0", True)
    assert service.saved() == {"BAT0": Limits(80, 90)}


def test_new_limits_end_the_override(service, supply_root: Path):
    service.full_charge("BAT0")
    service.set_limits("BAT0", 70, 75)
    assert service.override(service.battery("BAT0")) is None
    assert live(supply_root) == ("70", "75")


def test_override_forgotten_when_changed_elsewhere(service, supply_root: Path):
    service.full_charge("BAT0")
    (supply_root / "BAT0" / END).write_text("85")
    assert service.override(service.battery("BAT0")) is None
    assert service.overrides.get("BAT0") is None


def test_end_only_battery(tmp_path: Path, unit_dir: Path, systemctl):
    root = make_battery(tmp_path, start=None, behaviour=None)
    helper = HelperClient(helper_argv(root, unit_dir, systemctl[0]))
    helper.start()
    try:
        service = ChargeService(helper, OverrideStore(tmp_path / "c"), root, unit_dir)
        service.apply_preset("BAT0", PRESETS[0])
        assert read(root, "BAT0", END) == str(PRESETS[0].end)
        service.full_charge("BAT0")
        assert read(root, "BAT0", END) == "100"
        service.keep_after_reboot("BAT0", True)
        assert service.saved() == {"BAT0": Limits(None, PRESETS[0].end)}
    finally:
        helper.close()


def test_removed_battery_does_not_block_the_other(service, supply_root: Path, tmp_path: Path):
    make_battery(tmp_path, "BAT1")
    service.keep_after_reboot("BAT0", True)
    service.keep_after_reboot("BAT1", True)
    (supply_root / "BAT1").unlink()
    service.set_limits("BAT0", 60, 70)
    assert service.saved() == {"BAT0": Limits(60, 70), "BAT1": Limits(80, 90)}
    service.keep_after_reboot("BAT0", False)
    assert service.saved() == {"BAT1": Limits(80, 90)}


def test_full_charge_when_the_driver_raises_the_start(in_process, dell_driver, supply_root: Path):
    in_process.full_charge("BAT0")
    assert live(supply_root) == ("50", "100")
    assert in_process.override(in_process.battery("BAT0")) == Limits(80, 90)
    in_process.restore("BAT0")
    assert live(supply_root) == ("80", "90")


def test_limits_with_a_minimum_distance(in_process, dell_driver, supply_root: Path):
    in_process.set_limits("BAT0", 75, 80)
    assert in_process.set_limits("BAT0", 78, 90) is None
    assert live(supply_root) == ("78", "90")


def test_adjusted_limits_are_reported_and_saved(in_process, dell_driver, supply_root: Path):
    in_process.keep_after_reboot("BAT0", True)
    note = in_process.set_limits("BAT0", 40, 60)
    assert note == "BAT0: the driver changed 40–60 % to 50–60 %"
    assert live(supply_root) == ("50", "60")
    assert in_process.saved() == {"BAT0": Limits(50, 60)}


def test_restore_after_a_reboot_that_kept_the_limit_lifted(service, supply_root, tmp_path: Path):
    service.full_charge("BAT0")
    service.overrides = OverrideStore(tmp_path / "cache")  # the app starts again
    assert service.override(service.battery("BAT0")) == Limits(80, 90)
    service.restore("BAT0")
    assert live(supply_root) == ("80", "90")


def test_full_charge_needs_to_remember_the_limits(service, supply_root: Path, tmp_path: Path):
    (tmp_path / "cache").write_text("a file, so the directory can't be created")
    with pytest.raises(WriteError, match="cannot remember the current limits"):
        service.full_charge("BAT0")
    assert live(supply_root) == ("80", "90")
    assert service.overrides.get("BAT0") is None


def test_conflicts_use_etc(service, tmp_path: Path):
    assert service.conflicts() == []
