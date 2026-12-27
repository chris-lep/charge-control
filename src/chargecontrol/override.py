"""Memory of the limits in force before "Full charge until reboot".

Lifting the limit is temporary: the saved boot unit (if any) puts the limits
back at the next boot. Until then the app needs to know what to restore, also
after it was closed and opened again, so the previous limits are kept in
``~/.cache/charge-control/override.json``. They outlive a reboot, because
without a boot unit the firmware may keep the limit lifted. The service forgets
them once a limit is in force again.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

from .helper import Limits


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "charge-control"


class OverrideStore:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "override.json"
        self._limits: dict[str, Limits] = {}
        self._load()

    def _load(self) -> None:
        try:
            # Version 0.1.0 used one file per boot, override-<boot_id>.json.
            if not self.path.exists():
                for old in self.path.parent.glob("override-*.json"):
                    old.replace(self.path)
            raw = json.loads(self.path.read_text())
            self._limits = {
                name: Limits(entry.get("start"), int(entry["end"])) for name, entry in raw.items()
            }
        except (OSError, AttributeError, TypeError, ValueError, KeyError):  # missing or damaged
            self._limits = {}

    def get(self, battery: str) -> Limits | None:
        return self._limits.get(battery)

    def remember(self, battery: str, limits: Limits) -> None:
        """Record the limits to restore; a second call keeps the first value.

        Raises OSError if they can't be saved.
        """
        if battery not in self._limits:
            self._limits[battery] = limits
            try:
                self._save()
            except OSError:
                del self._limits[battery]
                raise

    def forget(self, battery: str) -> None:
        if self._limits.pop(battery, None) is not None:
            # A stale file does no harm: at worst Restore limits is offered once more.
            with contextlib.suppress(OSError):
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
