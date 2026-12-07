"""Presets, readable labels and descriptions (no I/O)."""

from __future__ import annotations

from dataclasses import dataclass

from .sysfs import Battery

FULL_START = 0
FULL_END = 100


@dataclass(frozen=True)
class Preset:
    label: str
    start: int
    end: int
    description: str


PRESETS = (
    Preset("Maximum lifespan", 50, 60, "For a laptop that is almost always plugged in"),
    Preset("Balanced", 75, 80, "Most of the capacity, much less wear"),
    Preset("Full capacity", FULL_START, FULL_END, "No limit"),
)

BEHAVIOUR_LABELS = {
    "auto": "Normal",
    "inhibit-charge": "Pause charging",
    "inhibit-charge-awake": "Pause charging while awake",
    "force-discharge": "Run on battery while plugged in",
}

BEHAVIOUR_NOTES = {
    "inhibit-charge": "The battery doesn't charge while plugged in, until you switch back.",
    "inhibit-charge-awake": "The battery only charges while the laptop sleeps.",
    "force-discharge": "The laptop runs on battery even when plugged in, until you switch "
    "back. Useful to calibrate the battery gauge; don't forget it.",
}


def behaviour_label(value: str) -> str:
    return BEHAVIOUR_LABELS.get(value, value)


def preset_values(preset: Preset, has_start: bool) -> tuple[int | None, int]:
    """The (start, end) a preset sets; start is None for drivers without a start threshold."""
    return (preset.start if has_start else None), preset.end


def matching_preset(start: int | None, end: int, has_start: bool) -> Preset | None:
    for preset in PRESETS:
        if preset_values(preset, has_start) == (start, end):
            return preset
    return None


def validation_error(start: int | None, end: int) -> str | None:
    if start is not None and start >= end:
        return "Start must be below stop."
    return None


def is_unlimited(start: int | None, end: int | None) -> bool:
    return end is not None and end >= FULL_END and not start


def range_text(start: int | None, end: int) -> str:
    return f"{end} %" if start is None else f"{start}–{end} %"


def describe(battery: Battery) -> str:
    """One sentence on how charging currently behaves, plus the current charge."""
    if not battery.has_limits:
        limit = "This battery's driver doesn't offer a charge limit."
    elif is_unlimited(battery.start, battery.end):
        limit = "No limit: the battery charges to 100 %."
    elif battery.start:
        limit = f"Charging stops at {battery.end} % and starts again below {battery.start} %."
    else:
        limit = f"Charging stops at {battery.end} %."
    if battery.capacity is None:
        return limit
    return f"{limit} Now {battery.capacity} %, {battery.status.lower()}."


def health_rows(battery: Battery) -> list[tuple[str, str]]:
    """(label, value) rows for the read-only health section; unknown values are left out."""
    health = battery.health
    rows = []
    if health.percent is not None:
        rows.append(
            (
                "Capacity",
                f"{health.percent:.0f} % of design "
                f"({health.full:.1f} of {health.design:.1f} {health.unit})",
            )
        )
    if health.cycles is not None:
        rows.append(("Charge cycles", str(health.cycles)))
    if health.technology:
        rows.append(("Chemistry", health.technology))
    return rows
