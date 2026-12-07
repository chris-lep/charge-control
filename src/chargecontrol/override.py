"""Per-boot memory of the limits in force before "Full charge until reboot".

Lifting the limit is temporary: the saved boot unit (if any) puts the limits
back at the next boot. Until then the app needs to know what to restore, also
after it was closed and opened again, so the previous limits are kept in
``~/.cache/charge-control/override-<boot_id>.json``. Files from earlier boots
are deleted.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .helper import Limits

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")


def boot_id(path: Path = BOOT_ID_PATH) -> str:
    return path.read_text().strip()


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "charge-control"


class OverrideStore:
    def __init__(self, directory: Path, boot: str) -> None:
        self.path = directory / f"override-{boot}.json"
        self._limits: dict[str, Limits] = {}
        self._load()

    def _load(self) -> None:
        if self.path.parent.is_dir():
            for old in self.path.parent.glob("override-*.json"):
                if old != self.path:
                    old.unlink(missing_ok=True)
        try:
            raw = json.loads(self.path.read_text())
            self._limits = {
                name: Limits(entry.get("start"), int(entry["end"])) for name, entry in raw.items()
            }
        except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError, KeyError):
            self._limits = {}

    def get(self, battery: str) -> Limits | None:
        return self._limits.get(battery)

    def remember(self, battery: str, limits: Limits) -> None:
        """Record the limits to restore; a second call keeps the first value."""
        if battery not in self._limits:
            self._limits[battery] = limits
            self._save()

    def forget(self, battery: str) -> None:
        if self._limits.pop(battery, None) is not None:
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            name: {"start": limits.start, "end": limits.end}
            for name, limits in sorted(self._limits.items())
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(self.path)
