from pathlib import Path

from chargecontrol import conflicts
from chargecontrol.helper import UNIT_NAME

SCRIPT = (
    "ExecStart=/bin/sh -c 'echo 80 > /sys/class/power_supply/BAT0/charge_control_end_threshold'\n"
)


def enable(etc: Path, unit: str) -> None:
    wants = etc / "systemd" / "system" / "multi-user.target.wants"
    wants.mkdir(parents=True, exist_ok=True)
    (wants / unit).symlink_to(f"/etc/systemd/system/{unit}")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_nothing_found_on_clean_system(tmp_path: Path):
    assert conflicts.find(tmp_path) == []


def test_enabled_units_are_reported_but_not_ours(tmp_path: Path):
    units = tmp_path / "systemd" / "system"
    write(units / "my-cap.service", SCRIPT)
    write(units / "disabled-cap.service", SCRIPT)
    write(units / UNIT_NAME, SCRIPT)
    write(units / "unrelated.service", "ExecStart=/bin/true\n")
    for unit in ("my-cap.service", UNIT_NAME, "unrelated.service"):
        enable(tmp_path, unit)
    found = conflicts.find(tmp_path)
    assert [c.source for c in found] == [str(units / "my-cap.service")]


def test_tmpfiles_udev_and_rc_local(tmp_path: Path):
    write(tmp_path / "tmpfiles.d" / "battery.conf", "w /sys/.../charge_stop_threshold - - - - 80\n")
    write(
        tmp_path / "udev" / "rules.d" / "90-bat.rules", 'ATTR{charge_control_end_threshold}="80"\n'
    )
    write(tmp_path / "rc.local", "echo 60 > /sys/.../charge_start_threshold\n")
    sources = [c.source for c in conflicts.find(tmp_path)]
    assert sources == [
        str(tmp_path / "tmpfiles.d" / "battery.conf"),
        str(tmp_path / "udev" / "rules.d" / "90-bat.rules"),
        str(tmp_path / "rc.local"),
    ]


def test_tlp_only_when_enabled_and_configured(tmp_path: Path):
    write(tmp_path / "tlp.conf", "#START_CHARGE_THRESH_BAT0=75\n")
    enable(tmp_path, "tlp.service")
    assert conflicts.find(tmp_path) == []  # commented out: TLP leaves thresholds alone
    write(tmp_path / "tlp.d" / "01-mine.conf", "STOP_CHARGE_THRESH_BAT0=80\n")
    found = conflicts.find(tmp_path)
    assert [c.source for c in found] == ["TLP"]
    assert "01-mine.conf" in found[0].detail


def test_tlp_disabled_is_ignored(tmp_path: Path):
    write(tmp_path / "tlp.conf", "STOP_CHARGE_THRESH_BAT0=80\n")
    assert conflicts.find(tmp_path) == []


def test_upower(tmp_path: Path):
    assert [c.source for c in conflicts.find(tmp_path, lambda: True)] == ["UPower"]
