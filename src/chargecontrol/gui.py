"""GTK 4 user interface."""

from __future__ import annotations

import threading
from collections.abc import Iterable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from . import override, sysfs  # noqa: E402
from .helper import Limits  # noqa: E402
from .limits import (  # noqa: E402
    BEHAVIOUR_NOTES,
    PRESETS,
    behaviour_label,
    describe,
    health_rows,
    is_unlimited,
    matching_preset,
    preset_values,
    range_text,
    validation_error,
)
from .privileged import HelperClient, WriteError  # noqa: E402
from .service import ChargeService  # noqa: E402
from .sysfs import Battery  # noqa: E402

APP_ID = "io.github.chris_lep.ChargeControl"
APP_NAME = "Charge Control"
REFRESH_SECONDS = 2
ERROR_SECONDS = 8
CUSTOM = "Custom"

UPOWER_BUS = "org.freedesktop.UPower"
UPOWER_DEVICE_PATH = "/org/freedesktop/UPower/devices/battery_"
# How UPower replaces characters that D-Bus doesn't allow in a path.
UPOWER_ESCAPES = str.maketrans({"-": "_", ".": "x", ":": "o"})
UPOWER_DEVICE_IFACE = "org.freedesktop.UPower.Device"
UPOWER_THRESHOLD_PROPERTY = "ChargeThresholdEnabled"


def upower_device_path(battery: str) -> str:
    return UPOWER_DEVICE_PATH + battery.translate(UPOWER_ESCAPES)


def upower_threshold_enabled(names: Iterable[str]) -> bool:
    """True if UPower's own charge limit is on for any of the batteries.

    Only newer UPower versions have the property; without it, or without
    UPower running, this is False.
    """
    flags = Gio.DBusProxyFlags.DO_NOT_AUTO_START | Gio.DBusProxyFlags.DO_NOT_CONNECT_SIGNALS
    for name in names:
        try:
            proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SYSTEM,
                flags,
                None,
                UPOWER_BUS,
                upower_device_path(name),
                UPOWER_DEVICE_IFACE,
                None,
            )
        except GLib.Error:
            continue
        value = proxy.get_cached_property(UPOWER_THRESHOLD_PROPERTY)
        if value is not None and value.unpack():
            return True
    return False


def _caption(text: str = "", css: str = "dim-label") -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class(css)
    label.add_css_class("caption")
    return label


def _typed_value(spin: Gtk.SpinButton) -> int | None:
    """The whole number in the entry, or None if there is none or it is out of range."""
    try:
        value = int(spin.get_text())
    except ValueError:
        return None
    low, high = spin.get_range()
    return value if low <= value <= high else None


def _controls(battery: Battery) -> tuple:
    """What decides which controls a card has; it is rebuilt when this changes."""
    return battery.name, battery.has_limits, battery.has_start, battery.behaviours


class BatteryCard(Gtk.Frame):
    """Controls and health for one battery."""

    def __init__(self, window: MainWindow, battery: Battery) -> None:
        super().__init__()
        self.window = window
        self.name = battery.name
        self.battery = battery
        self.controls = _controls(battery)
        self.intended: Limits | None = None
        self._updating = False
        self._shown: tuple[int | None, int | None] = (None, None)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=8,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )
        esc = GLib.markup_escape_text
        maker = " ".join(filter(None, (battery.health.manufacturer, battery.health.model)))
        title = Gtk.Label(xalign=0)
        title.set_markup(
            f"<b>Battery {esc(battery.name)}</b>"
            + (f"\n<small>{esc(maker)}</small>" if maker else "")
        )
        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(title)
        box.append(self.status)

        self.override_box = Gtk.Box(spacing=8, visible=False)
        self.override_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.override_label.add_css_class("warning")
        self.restore_button = Gtk.Button(label="Restore limits")
        self.restore_button.connect("clicked", lambda _b: self._run(window.service.restore))
        self.override_box.append(self.override_label)
        self.override_box.append(self.restore_button)
        box.append(self.override_box)

        self.grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self._row = 0
        if battery.has_limits:
            self._build_limits(battery)
        self.behaviour: Gtk.DropDown | None = None
        if battery.behaviours:
            self._build_behaviour(battery)
        box.append(self.grid)

        self.health = Gtk.Grid(column_spacing=12, row_spacing=4)
        rows = health_rows(battery)
        if rows:
            heading = Gtk.Label(xalign=0, margin_top=4)
            heading.set_markup("<b>Health</b>")
            box.append(heading)
            box.append(self.health)
        self.set_child(box)
        self.update(battery, {}, None)

    # --- construction -------------------------------------------------------

    def _add_row(self, text: str, widget: Gtk.Widget) -> None:
        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class("dim-label")
        self.grid.attach(label, 0, self._row, 1, 1)
        self.grid.attach(widget, 1, self._row, 1, 1)
        self._row += 1

    def _build_limits(self, battery: Battery) -> None:
        choices = [CUSTOM]
        for preset in PRESETS:
            start, end = preset_values(preset, battery.has_start)
            choices.append(f"{preset.label} ({range_text(start, end)})")
        self.preset = Gtk.DropDown.new_from_strings(choices)
        self.preset.set_tooltip_text("\n".join(f"{p.label}: {p.description}" for p in PRESETS))
        self.preset.connect("notify::selected", self._on_preset)
        self._add_row("Preset", self.preset)

        self.start: Gtk.SpinButton | None = None
        if battery.has_start:
            self.start = Gtk.SpinButton.new_with_range(0, 99, 1)
            self.start.set_halign(Gtk.Align.START)
            self.start.set_tooltip_text("Charging starts only when the charge is below this")
            self.start.connect("changed", self._on_spin)
            self._add_row("Start charging below (%)", self.start)

        stop_box = Gtk.Box(spacing=8)
        self.end = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.end.set_tooltip_text("Charging stops at this charge")
        self.end.connect("changed", self._on_spin)
        self.apply_button = Gtk.Button(label="Apply")
        self.apply_button.add_css_class("suggested-action")
        self.apply_button.connect("clicked", self._on_apply)
        stop_box.append(self.end)
        stop_box.append(self.apply_button)
        self._add_row("Stop charging at (%)", stop_box)

        self.invalid = _caption(css="error")
        self.invalid.set_visible(False)
        self.grid.attach(self.invalid, 1, self._row, 1, 1)
        self._row += 1

        keep_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        keep_line = Gtk.Box(spacing=8)
        self.keep = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.keep.connect("notify::active", self._on_keep)
        self.save_button = Gtk.Button(label="Save current limits", visible=False)
        self.save_button.connect(
            "clicked", lambda _b: self._run(self.window.service.keep_after_reboot, True)
        )
        keep_line.append(self.keep)
        keep_line.append(self.save_button)
        self.keep_note = _caption()
        keep_box.append(keep_line)
        keep_box.append(self.keep_note)
        self._add_row("Keep after reboot", keep_box)

        self.full_button = Gtk.Button(
            label="Full charge until reboot",
            halign=Gtk.Align.START,
            tooltip_text="Charge to 100 % once, e.g. before a trip. Restore limits brings your "
            "limits back. So does a reboot, if Keep after reboot is on.",
        )
        self.full_button.connect("clicked", lambda _b: self._run(self.window.service.full_charge))
        self.grid.attach(self.full_button, 1, self._row, 1, 1)
        self._row += 1

    def _build_behaviour(self, battery: Battery) -> None:
        self._behaviours = list(battery.behaviours)
        self.behaviour = Gtk.DropDown.new_from_strings(
            [behaviour_label(b) for b in self._behaviours]
        )
        self.behaviour.connect("notify::selected", self._on_behaviour)
        self.behaviour_note = _caption()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.behaviour.set_halign(Gtk.Align.START)
        box.append(self.behaviour)
        box.append(self.behaviour_note)
        self._add_row("Charging", box)

    # --- state -> widgets ---------------------------------------------------

    def update(self, battery: Battery, saved: dict[str, Limits], lifted: Limits | None) -> None:
        self._updating = True
        try:
            self.battery = battery
            self.status.set_text(describe(battery))
            if battery.has_limits:
                self.intended = lifted or Limits(battery.start, battery.end)
                self._update_limits(battery, saved.get(battery.name), lifted)
            if self.behaviour is not None:
                self._update_behaviour(battery, battery.name in saved)
            self._update_health(battery)
        finally:
            self._updating = False

    def _update_limits(self, battery: Battery, saved: Limits | None, lifted: Limits | None) -> None:
        intended = self.intended
        target = (intended.start, intended.end)
        # Leave the spin buttons alone while they hold unapplied edits.
        if self._spin_values() == self._shown or self._shown == (None, None):
            if self.start is not None and intended.start is not None:
                self.start.set_value(intended.start)
            self.end.set_value(intended.end)
            self._shown = target
        preset = matching_preset(intended.start, intended.end, battery.has_start)
        index = PRESETS.index(preset) + 1 if preset else 0
        if self.preset.get_selected() != index:
            self.preset.set_selected(index)
        self._update_apply()

        self.keep.set_active(saved is not None)
        if saved is None:
            self.keep_note.set_text("Off: after a reboot the limits are whatever the firmware kept")
            self.save_button.set_visible(False)
        else:
            text = f"Saved: {range_text(saved.start, saved.end)}"
            differs = saved != intended
            if differs:
                text += ", not the current limits"
            self.keep_note.set_text(text)
            self.save_button.set_visible(differs)

        self.override_box.set_visible(lifted is not None)
        if lifted is not None:
            until = "until you restore it"
            if saved is not None:
                until += " or reboot"
            self.override_label.set_text(f"Limit lifted: charging to 100 % {until}.")
            self.restore_button.set_tooltip_text(f"Back to {range_text(lifted.start, lifted.end)}")
        self.full_button.set_sensitive(
            lifted is None and not is_unlimited(battery.start, battery.end)
        )

    def _update_behaviour(self, battery: Battery, kept: bool) -> None:
        if battery.behaviour in self._behaviours:
            index = self._behaviours.index(battery.behaviour)
            if self.behaviour.get_selected() != index:
                self.behaviour.set_selected(index)
        note = BEHAVIOUR_NOTES.get(battery.behaviour or "", "")
        if note and kept:
            note += " Back to Normal after a reboot."
        self.behaviour_note.set_text(note)
        self.behaviour_note.set_visible(bool(note))

    def _update_health(self, battery: Battery) -> None:
        while child := self.health.get_first_child():
            self.health.remove(child)
        for row, (label, value) in enumerate(health_rows(battery)):
            name = Gtk.Label(label=label, xalign=0)
            name.add_css_class("dim-label")
            self.health.attach(name, 0, row, 1, 1)
            self.health.attach(Gtk.Label(label=value, xalign=0, selectable=True), 1, row, 1, 1)

    def _spin_values(self) -> tuple[int | None, int | None]:
        """The numbers as typed; None for no start threshold or an unusable entry.

        A spin button's own value lags behind its text until Enter or Tab.
        """
        start = _typed_value(self.start) if self.start is not None else None
        return start, _typed_value(self.end)

    def _update_apply(self) -> None:
        start, end = self._spin_values()
        if self.start is not None and start is None:
            error = "Start must be a whole number from 0 to 99."
        elif end is None:
            error = "Stop must be a whole number from 1 to 100."
        else:
            error = validation_error(start, end)
        self.invalid.set_text(error or "")
        self.invalid.set_visible(error is not None)
        changed = self.intended is not None and (start, end) != (
            self.intended.start,
            self.intended.end,
        )
        self.apply_button.set_sensitive(changed and error is None)

    # --- widgets -> sysfs ---------------------------------------------------

    def _run(self, func, *args) -> None:
        self._shown = (None, None)  # show the outcome, not stale edits
        self.window.run(func, self.name, *args)

    def _on_spin(self, _spin: Gtk.SpinButton) -> None:
        if not self._updating:
            self._update_apply()

    def _on_apply(self, _button: Gtk.Button) -> None:
        self._run(self.window.service.set_limits, *self._spin_values())

    def _on_preset(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._updating:
            return
        index = dropdown.get_selected()
        if 1 <= index <= len(PRESETS):
            self._run(self.window.service.apply_preset, PRESETS[index - 1])

    def _on_keep(self, switch: Gtk.Switch, _pspec) -> None:
        if not self._updating:
            self._run(self.window.service.keep_after_reboot, switch.get_active())

    def _on_behaviour(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._updating:
            return
        index = dropdown.get_selected()
        if index < len(self._behaviours) and self._behaviours[index] != self.battery.behaviour:
            self._run(self.window.service.set_behaviour, self._behaviours[index])


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, service: ChargeService, client: HelperClient) -> None:
        super().__init__(application=app, title=APP_NAME, default_width=520, default_height=640)
        self.service = service
        self.client = client
        self.cards: dict[str, BatteryCard] = {}

        header = Gtk.HeaderBar()
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda _b: self.refresh(conflicts=True))
        header.pack_start(refresh)
        self.set_titlebar(header)

        self.banner = Gtk.Box(
            spacing=8, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12
        )
        self.banner_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.unlock = Gtk.Button(label="Unlock")
        self.unlock.connect("clicked", lambda _b: self.authorize())
        self.banner.append(self.banner_label)
        self.banner.append(self.unlock)

        self.conflicts = Gtk.Label(
            xalign=0, wrap=True, margin_start=12, margin_end=12, margin_top=6, visible=False
        )
        self.conflicts.add_css_class("warning")

        self.status = Gtk.Label(
            xalign=0, wrap=True, margin_start=12, margin_end=12, margin_bottom=6, visible=False
        )
        self.status.add_css_class("error")
        self._status_timeout = 0

        self.list = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=10,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )
        scroller = Gtk.ScrolledWindow(vexpand=True, child=self.list)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(self.banner)
        root.append(self.conflicts)
        root.append(scroller)
        root.append(self.status)
        self.set_child(root)

        self.refresh(conflicts=True)
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)
        self.authorize()

    # --- authorization ------------------------------------------------------

    def _set_locked(self, locked: bool, message: str = "") -> None:
        self.banner.set_visible(locked)
        self.banner_label.set_text(message)
        self.list.set_sensitive(not locked)

    def authorize(self) -> None:
        """Start the root helper in a thread, so the window stays responsive
        while the polkit password dialog is open."""
        self._set_locked(True, "Waiting for authorization…")
        self.unlock.set_sensitive(False)

        def done(error: str | None) -> bool:
            self.unlock.set_sensitive(True)
            if error:
                self._set_locked(True, f"Read-only: {error}.")
            else:
                self._set_locked(False)
            return GLib.SOURCE_REMOVE

        def work() -> None:
            try:
                self.client.start()
                error = None
            except WriteError as exc:
                error = str(exc)
            GLib.idle_add(done, error)

        threading.Thread(target=work, daemon=True).start()

    # --- actions ------------------------------------------------------------

    def run(self, func, *args) -> None:
        """Run a service operation and show its error, or the note it returns."""
        try:
            message = func(*args)
        except WriteError as exc:
            message = str(exc)
        if message:
            self.show_error(message)
        self.refresh(conflicts=True)

    def show_error(self, message: str) -> None:
        self.status.set_text(message)
        self.status.set_visible(True)
        if self._status_timeout:
            GLib.source_remove(self._status_timeout)

        def hide() -> bool:
            self.status.set_visible(False)
            self._status_timeout = 0
            return GLib.SOURCE_REMOVE

        self._status_timeout = GLib.timeout_add_seconds(ERROR_SECONDS, hide)

    def _tick(self) -> bool:
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self, conflicts: bool = False) -> None:
        batteries = self.service.batteries()
        saved = self.service.saved()
        shown = [card.controls for card in self.cards.values()]
        if [_controls(b) for b in batteries] != shown or self.list.get_first_child() is None:
            while child := self.list.get_first_child():
                self.list.remove(child)
            self.cards = {}
            for battery in batteries:
                card = BatteryCard(self, battery)
                self.cards[battery.name] = card
                self.list.append(card)
            if not batteries:
                self.list.append(Gtk.Label(label="No battery found in /sys/class/power_supply"))
        for battery in batteries:
            lifted = self.service.override(battery) if battery.has_limits else None
            self.cards[battery.name].update(battery, saved, lifted)
        if conflicts:
            self._show_conflicts()
        if self.list.get_sensitive() and not self.client.running:
            self._set_locked(True, "Read-only: the helper has stopped.")

    def _show_conflicts(self) -> None:
        found = self.service.conflicts()
        self.conflicts.set_visible(bool(found))
        if found:
            esc = GLib.markup_escape_text
            lines = [f"• <tt>{esc(c.source)}</tt>: {esc(c.detail)}" for c in found]
            self.conflicts.set_markup(
                "<b>Other software may override these limits:</b>\n" + "\n".join(lines)
            )


class ChargeControlApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.client = HelperClient()
        self.window: MainWindow | None = None

    def do_activate(self) -> None:
        if self.window is None:
            store = override.OverrideStore(override.cache_dir())
            service = ChargeService(
                self.client,
                store,
                upower_enabled=lambda: upower_threshold_enabled(b.name for b in sysfs.discover()),
            )
            self.window = MainWindow(self, service, self.client)
        self.window.present()

    def do_shutdown(self) -> None:
        self.client.close()
        Gtk.Application.do_shutdown(self)


def main() -> int:
    # WM_CLASS / app id must match the .desktop file name for the menu icon and
    # taskbar grouping to work.
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(APP_NAME)
    Gtk.Window.set_default_icon_name(APP_ID)
    return ChargeControlApp().run(None)
