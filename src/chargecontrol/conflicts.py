"""Find other software that sets charge thresholds and may override ours.

Checked (all read-only):

- enabled systemd units in /etc/systemd/system, tmpfiles.d and udev rules in
  /etc, and /etc/rc.local that mention a threshold attribute;
- TLP, when it is enabled and its configuration sets thresholds;
- UPower's own charge limit (newer UPower versions, used by GNOME), through a
  callable the GUI provides, since it needs D-Bus.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .helper import UNIT_NAME

ETC = Path("/etc")
THRESHOLD = re.compile(r"charge_control_(start|end)_threshold|charge_(start|stop)_threshold")
TLP_THRESHOLD = re.compile(r"^\s*(START|STOP)_CHARGE_THRESH_\w+\s*=", re.MULTILINE)
TLP_UNIT = "tlp.service"
UNIT_DIR = "systemd/system"


@dataclass(frozen=True)
class Conflict:
    source: str
    detail: str


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _enabled(etc: Path, unit: str) -> bool:
    """True if any target in /etc wants ``unit`` (systemctl enable creates these links)."""
    units = etc / UNIT_DIR
    return units.is_dir() and any(units.glob(f"*.wants/{unit}"))


def _mentions_threshold(paths: Iterable[Path]) -> list[Path]:
    return [p for p in sorted(paths) if p.is_file() and THRESHOLD.search(_read(p))]


def boot_scripts(etc: Path = ETC) -> list[Conflict]:
    found = [
        Conflict(str(p), "enabled systemd unit that sets charge thresholds")
        for p in _mentions_threshold((etc / UNIT_DIR).glob("*.service"))
        if p.name != UNIT_NAME and _enabled(etc, p.name)
    ]
    found += [
        Conflict(str(p), "tmpfiles.d entry that sets charge thresholds")
        for p in _mentions_threshold((etc / "tmpfiles.d").glob("*.conf"))
    ]
    found += [
        Conflict(str(p), "udev rule that sets charge thresholds")
        for p in _mentions_threshold((etc / "udev" / "rules.d").glob("*.rules"))
    ]
    found += [
        Conflict(str(p), "startup script that sets charge thresholds")
        for p in _mentions_threshold([etc / "rc.local"])
    ]
    return found


def tlp(etc: Path = ETC) -> list[Conflict]:
    if not _enabled(etc, TLP_UNIT):
        return []
    configs = [etc / "tlp.conf", *sorted((etc / "tlp.d").glob("*.conf"))]
    setting = [p for p in configs if p.is_file() and TLP_THRESHOLD.search(_read(p))]
    if not setting:
        return []
    files = ", ".join(str(p) for p in setting)
    return [Conflict("TLP", f"sets charge thresholds at boot and on power changes ({files})")]


def upower(enabled: Callable[[], bool]) -> list[Conflict]:
    if not enabled():
        return []
    return [
        Conflict(
            "UPower",
            "its charge limit is on (often from the desktop's battery settings) and "
            "may set its own thresholds",
        )
    ]


def find(etc: Path = ETC, upower_enabled: Callable[[], bool] = lambda: False) -> list[Conflict]:
    return boot_scripts(etc) + tlp(etc) + upower(upower_enabled)
