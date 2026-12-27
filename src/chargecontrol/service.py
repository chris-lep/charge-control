"""GUI-independent operations: read batteries, change limits, keep them after reboot."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import conflicts, sysfs
from .helper import BEHAVIOUR_DEFAULT, DEFAULT_UNIT_DIR, UNIT_NAME, Limits, parse_unit
from .limits import FULL_END, FULL_START, Preset, is_unlimited, preset_values, range_text
from .override import OverrideStore
from .privileged import Requester, WriteError
from .sysfs import Battery


class ChargeService:
    def __init__(
        self,
        client: Requester,
        overrides: OverrideStore,
        root: Path = sysfs.POWER_SUPPLY_ROOT,
        unit_dir: Path = DEFAULT_UNIT_DIR,
        etc: Path = conflicts.ETC,
        upower_enabled: Callable[[], bool] = lambda: False,
    ) -> None:
        self.client = client
        self.overrides = overrides
        self.root = root
        self.unit_dir = unit_dir
        self.etc = etc
        self.upower_enabled = upower_enabled

    # --- reading ------------------------------------------------------------

    def batteries(self) -> list[Battery]:
        return sysfs.discover(self.root)

    def battery(self, name: str) -> Battery:
        return sysfs.read_battery(self.root / name)

    def saved(self) -> dict[str, Limits]:
        """Limits restored at boot, per battery (empty if nothing is kept)."""
        try:
            return parse_unit((self.unit_dir / UNIT_NAME).read_text())
        except OSError:
            return {}

    def override(self, battery: Battery) -> Limits | None:
        """The limits "Full charge until reboot" replaced, while it is in effect.

        Only the stop threshold counts: some drivers don't accept a start of 0
        and set their own minimum instead.
        """
        remembered = self.overrides.get(battery.name)
        if remembered is not None and battery.end is not None and battery.end < FULL_END:
            # Limits were changed some other way since, or a reboot brought them
            # back; nothing left to restore.
            self.overrides.forget(battery.name)
            return None
        return remembered

    def intended(self, battery: Battery) -> Limits:
        """The limits the user chose: the live ones, unless temporarily lifted."""
        override = self.override(battery)
        if override is not None:
            return override
        if battery.end is None:
            raise WriteError(f"{battery.name} has no charge limit")
        return Limits(battery.start, battery.end)

    def conflicts(self) -> list[conflicts.Conflict]:
        return conflicts.find(self.etc, self.upower_enabled)

    # --- changing -----------------------------------------------------------

    def _write_limits(self, name: str, start: int | None, end: int) -> Limits:
        """Write limits and return those in force: some drivers adjust the values."""
        self.client.request("set_limits", battery=name, start=start, end=end)
        battery = self.battery(name)
        if battery.end is None or (start is not None and battery.start is None):
            return Limits(start, end)  # can't be read back
        return Limits(None if start is None else battery.start, battery.end)

    def set_limits(self, name: str, start: int | None, end: int) -> str | None:
        """Set new limits; also kept after reboot if that is on for ``name``.

        Returns a note for the user if the driver chose other values.
        """
        actual = self._write_limits(name, start, end)
        self.overrides.forget(name)
        saved = self.saved()
        if name in saved and saved[name] != actual:
            saved[name] = actual
            self._persist(saved)
        if actual == Limits(start, end):
            return None
        return (
            f"{name}: the driver changed {range_text(start, end)} "
            f"to {range_text(actual.start, actual.end)}"
        )

    def apply_preset(self, name: str, preset: Preset) -> str | None:
        return self.set_limits(name, *preset_values(preset, self.battery(name).has_start))

    def set_behaviour(self, name: str, value: str) -> None:
        self.client.request("set_behaviour", battery=name, value=value)

    def keep_after_reboot(self, name: str, keep: bool) -> None:
        """Save the intended limits of ``name`` for boot, or stop doing so."""
        saved = self.saved()
        if keep:
            saved[name] = self.intended(self.battery(name))
        else:
            saved.pop(name, None)
        self._persist(saved)

    def _persist(self, saved: dict[str, Limits]) -> None:
        if not saved:
            self.client.request("unpersist")
            return
        limits = {name: {"start": lim.start, "end": lim.end} for name, lim in saved.items()}
        self.client.request("persist", limits=limits)

    def full_charge(self, name: str) -> None:
        """Lift the limit until :meth:`restore`, or a reboot if limits are saved for boot."""
        battery = self.battery(name)
        if battery.end is None:
            raise WriteError(f"{name} has no charge limit")
        if is_unlimited(battery.start, battery.end):
            return
        try:
            self.overrides.remember(name, Limits(battery.start, battery.end))
        except OSError as exc:
            raise WriteError(f"{name}: cannot remember the current limits: {exc}") from None
        try:
            if battery.behaviour not in (None, BEHAVIOUR_DEFAULT):
                self.set_behaviour(name, BEHAVIOUR_DEFAULT)  # a pause would block the charge
            self._write_limits(name, FULL_START if battery.has_start else None, FULL_END)
        except WriteError:
            self.overrides.forget(name)
            raise

    def restore(self, name: str) -> None:
        """Undo :meth:`full_charge`."""
        remembered = self.overrides.get(name)
        if remembered is None:
            raise WriteError(f"{name}: no limits to restore")
        self._write_limits(name, remembered.start, remembered.end)
        self.overrides.forget(name)
