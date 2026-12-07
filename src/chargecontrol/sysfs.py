"""Read-only access to batteries in sysfs (/sys/class/power_supply)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .helper import BEHAVIOUR, END, START, parse_choices

POWER_SUPPLY_ROOT = Path("/sys/class/power_supply")
# energy_* is in µWh and charge_* in µAh.
MICRO = 1_000_000


@dataclass(frozen=True)
class Health:
    full: float | None  # Wh or Ah, see unit
    design: float | None
    unit: str
    cycles: int | None  # None when the driver doesn't count (reports 0)
    technology: str
    manufacturer: str
    model: str

    @property
    def percent(self) -> float | None:
        """Full-charge capacity as a percentage of the design capacity."""
        if self.full is None or not self.design:
            return None
        return 100 * self.full / self.design


@dataclass(frozen=True)
class Battery:
    name: str
    capacity: int | None  # current charge in %
    status: str  # Charging, Discharging, Not charging, Full, Unknown
    start: int | None  # None when the driver has no start threshold
    end: int | None  # None when the driver has no charge limit at all
    behaviours: tuple[str, ...]  # empty when the driver has no charge_behaviour
    behaviour: str | None
    health: Health

    @property
    def has_start(self) -> bool:
        return self.start is not None

    @property
    def has_limits(self) -> bool:
        return self.end is not None


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    text = _read(path)
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None


def _amount(directory: Path, kind: str) -> tuple[float | None, float | None]:
    full = _read_int(directory / f"{kind}_full")
    design = _read_int(directory / f"{kind}_full_design")
    return (
        full / MICRO if full is not None else None,
        design / MICRO if design is not None else None,
    )


def read_health(directory: Path) -> Health:
    full, design = _amount(directory, "energy")
    unit = "Wh"
    if full is None and design is None:
        full, design = _amount(directory, "charge")
        unit = "Ah"
    cycles = _read_int(directory / "cycle_count")
    return Health(
        full=full,
        design=design,
        unit=unit,
        cycles=cycles or None,
        technology=_read(directory / "technology") or "",
        manufacturer=_read(directory / "manufacturer") or "",
        model=_read(directory / "model_name") or "",
    )


def read_battery(directory: Path) -> Battery:
    behaviours, active = parse_choices(_read(directory / BEHAVIOUR) or "")
    return Battery(
        name=directory.name,
        capacity=_read_int(directory / "capacity"),
        status=_read(directory / "status") or "Unknown",
        start=_read_int(directory / START),
        end=_read_int(directory / END),
        behaviours=tuple(behaviours),
        behaviour=active,
        health=read_health(directory),
    )


def is_system_battery(directory: Path) -> bool:
    """True for the laptop's own batteries, false for mice, headsets, chargers."""
    return _read(directory / "type") == "Battery" and _read(directory / "scope") != "Device"


def discover(root: Path = POWER_SUPPLY_ROOT) -> list[Battery]:
    """Return the system batteries under ``root``, sorted by name."""
    if not root.is_dir():
        return []
    return [
        read_battery(p)
        for p in sorted(root.iterdir(), key=lambda p: p.name)
        if p.is_dir() and is_system_battery(p)
    ]
