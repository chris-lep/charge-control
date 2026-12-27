"""GUI smoke tests against a fake battery and the real helper protocol.

Skipped where PyGObject/GTK 4 or a display is unavailable (e.g. in an
environment that can't see the system's GTK). See "make test-all" in the README.
"""

import os
from pathlib import Path

import pytest
from conftest import make_battery, make_supply, read

from chargecontrol.helper import END, START, Limits
from chargecontrol.limits import PRESETS
from chargecontrol.override import OverrideStore
from chargecontrol.service import ChargeService

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk
except (ValueError, ImportError):
    pytest.skip("GTK 4 not available", allow_module_level=True)
if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) or not Gtk.init_check():
    pytest.skip("no display", allow_module_level=True)

from chargecontrol import gui  # noqa: E402


def spin(until, timeout=5.0):
    ctx = GLib.MainContext.default()
    deadline = GLib.get_monotonic_time() + timeout * 1e6
    while not until() and GLib.get_monotonic_time() < deadline:
        ctx.iteration(False)
    assert until()


@pytest.fixture(scope="module")
def app():
    application = Gtk.Application(application_id=None)
    application.register(None)
    return application


@pytest.fixture
def window(app, client, supply_root: Path, unit_dir: Path, tmp_path: Path):
    client.close()  # the window starts it itself, as with pkexec
    service = ChargeService(
        client,
        OverrideStore(tmp_path / "cache"),
        root=supply_root,
        unit_dir=unit_dir,
        etc=tmp_path / "etc",
    )
    win = gui.MainWindow(app, service, client)
    spin(lambda: client.running and win.list.get_sensitive())
    yield win
    client.close()
    win.destroy()


def test_one_card_per_system_battery(window):
    assert list(window.cards) == ["BAT0"]
    card = window.cards["BAT0"]
    assert "starts again below 80 %" in card.status.get_text()
    assert (card.start.get_value(), card.end.get_value()) == (80, 90)
    assert card.preset.get_selected() == 0  # Custom
    assert not card.apply_button.get_sensitive()
    assert not card.keep.get_active()
    assert not window.conflicts.get_visible()


def test_apply_custom_limits(window, supply_root: Path):
    card = window.cards["BAT0"]
    card.start.set_value(95)  # above stop: invalid
    assert card.invalid.get_visible() and not card.apply_button.get_sensitive()
    card.start.set_value(60)
    card.end.set_value(70)
    assert card.apply_button.get_sensitive()
    card.apply_button.emit("clicked")
    assert (read(supply_root, "BAT0", START), read(supply_root, "BAT0", END)) == ("60", "70")
    assert not card.apply_button.get_sensitive()


def test_typed_limits_survive_a_refresh_and_apply(window, supply_root: Path):
    card = window.cards["BAT0"]
    card.end.set_text("")  # halfway through typing, without Enter or Tab
    assert card.invalid.get_visible() and not card.apply_button.get_sensitive()
    window.refresh()
    assert card.end.get_text() == ""
    card.end.set_text("95")
    window.refresh()
    assert card.end.get_text() == "95"
    assert card.apply_button.get_sensitive()
    card.apply_button.emit("clicked")
    assert read(supply_root, "BAT0", END) == "95"
    assert not card.apply_button.get_sensitive()


def test_typed_limit_out_of_range(window):
    card = window.cards["BAT0"]
    card.end.set_text("150")
    assert "from 1 to 100" in card.invalid.get_text()
    assert not card.apply_button.get_sensitive()


def test_lifted_limit_mentions_reboot_only_if_kept(window):
    card = window.cards["BAT0"]
    card.full_button.emit("clicked")
    assert "reboot" not in card.override_label.get_text()
    card.keep.set_active(True)
    assert "or reboot" in card.override_label.get_text()


def test_note_from_the_service_is_shown(window):
    window.run(lambda: "the driver changed it")
    assert window.status.get_visible()
    assert window.status.get_text() == "the driver changed it"


def test_preset_and_keep_after_reboot(window, supply_root: Path):
    card = window.cards["BAT0"]
    card.preset.set_selected(PRESETS.index(PRESETS[1]) + 1)
    assert read(supply_root, "BAT0", END) == str(PRESETS[1].end)
    card.keep.set_active(True)
    assert window.service.saved() == {"BAT0": Limits(PRESETS[1].start, PRESETS[1].end)}
    assert card.keep.get_active()
    assert "Saved: 75–80 %" in card.keep_note.get_text()


def test_full_charge_banner_and_restore(window, supply_root: Path):
    card = window.cards["BAT0"]
    card.full_button.emit("clicked")
    assert read(supply_root, "BAT0", END) == "100"
    assert card.override_box.get_visible()
    assert not card.full_button.get_sensitive()
    assert card.end.get_value() == 90  # controls show the limits that come back
    card.restore_button.emit("clicked")
    assert read(supply_root, "BAT0", END) == "90"
    assert not card.override_box.get_visible()


def test_behaviour_dropdown(window, supply_root: Path):
    card = window.cards["BAT0"]
    card.behaviour.set_selected(1)
    assert read(supply_root, "BAT0", "charge_behaviour") == "inhibit-charge"


def test_error_is_shown(window):
    window.run(window.service.set_limits, "BAT7", 50, 60)
    assert window.status.get_visible()
    assert "no such battery" in window.status.get_text()


def test_unlock_again_after_the_helper_died(window, supply_root: Path):
    window.client._proc.kill()
    window.client._proc.wait()
    window.refresh()
    assert window.banner.get_visible() and not window.list.get_sensitive()
    window.unlock.emit("clicked")
    spin(lambda: window.list.get_sensitive())
    assert not window.banner.get_visible()
    window.run(window.service.set_limits, "BAT0", 60, 70)
    assert read(supply_root, "BAT0", END) == "70"


def test_no_battery(app, client, tmp_path: Path):
    root = make_supply(tmp_path / "desktop", "AC", {"type": "Mains"})
    service = ChargeService(client, OverrideStore(tmp_path / "c"), root, tmp_path, tmp_path)
    win = gui.MainWindow(app, service, client)
    spin(lambda: win.list.get_sensitive())
    assert "No battery found" in win.list.get_first_child().get_text()
    win.destroy()


def test_thresholds_that_appear_later(window, tmp_path: Path):
    root = make_battery(tmp_path, "BAT1", start=None, end=None, behaviour=None)
    window.refresh()
    assert not window.cards["BAT1"].battery.has_limits
    (root / "BAT1" / START).write_text("75")
    (root / "BAT1" / END).write_text("80")
    window.refresh()
    card = window.cards["BAT1"]
    assert (card.start.get_value(), card.end.get_value()) == (75, 80)


def test_upower_device_path():
    prefix = "/org/freedesktop/UPower/devices/battery_"
    assert gui.upower_device_path("BAT0") == f"{prefix}BAT0"
    assert gui.upower_device_path("macsmc-battery") == f"{prefix}macsmc_battery"
    assert gui.upower_device_path("a.b:c") == f"{prefix}axboc"


def test_conflicts_banner(window, tmp_path: Path):
    units = tmp_path / "etc" / "systemd" / "system"
    wants = units / "multi-user.target.wants"
    wants.mkdir(parents=True, exist_ok=True)
    (units / "cap.service").write_text("echo 80 > .../charge_control_end_threshold\n")
    (wants / "cap.service").symlink_to(units / "cap.service")
    window.refresh(conflicts=True)
    assert window.conflicts.get_visible()
    assert "cap.service" in window.conflicts.get_label()
