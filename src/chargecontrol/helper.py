"""Privileged writer for battery charge settings.

This file is run as root through ``pkexec /usr/bin/python3 -I helper.py``.
Because of ``-I`` it cannot import the rest of the package, so it must stay
self-contained and use only the standard library. (The unprivileged side may
import it, to share the unit file format.)

Protocol: one JSON object per line on stdin, one JSON reply per line on stdout.
On start the helper prints ``{"ready": true}``.

    {"id": 1, "op": "set_limits", "battery": "BAT0", "start": 75, "end": 80}
    {"id": 2, "op": "set_behaviour", "battery": "BAT0", "value": "auto"}
    {"id": 3, "op": "persist", "limits": {"BAT0": {"start": 75, "end": 80}}}
    {"id": 4, "op": "unpersist"}

    reply:  {"id": 1, "ok": true}
            {"id": 1, "ok": false, "error": "..."}

``start`` may be null for drivers that only have an end threshold.

"persist" writes a systemd unit that restores the limits at boot, built only
from validated battery names and integers, and enables it. "unpersist"
disables and removes it. The helper exits when stdin is closed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

DEFAULT_SYSFS = Path("/sys/class/power_supply")
DEFAULT_UNIT_DIR = Path("/etc/systemd/system")
DEFAULT_SYSTEMCTL = "systemctl"
UNIT_NAME = "charge-control.service"

START = "charge_control_start_threshold"
END = "charge_control_end_threshold"
BEHAVIOUR = "charge_behaviour"
BEHAVIOUR_DEFAULT = "auto"

BATTERY_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
SAVED_PREFIX = "# charge-control:"
SAVED_LINE = re.compile(r"(?P<name>\S+)(?: start=(?P<start>\d+))? end=(?P<end>\d+)")
SYSTEMCTL_TIMEOUT = 30


class RequestError(Exception):
    pass


@dataclass(frozen=True)
class Limits:
    start: int | None
    end: int


# --- validation -------------------------------------------------------------


def check_name(name: object) -> str:
    if not isinstance(name, str) or not BATTERY_NAME.fullmatch(name) or name in (".", ".."):
        raise RequestError(f"invalid battery name: {name!r}")
    return name


def check_battery(root: Path, name: object) -> Path:
    """Return the directory of battery ``name``, which must be a real battery."""
    directory = root / check_name(name)
    try:
        kind = (directory / "type").read_text().strip()
    except OSError:
        raise RequestError(f"no such battery: {name!r}") from None
    if kind != "Battery":
        raise RequestError(f"{name!r} is not a battery")
    return directory


def attr_path(directory: Path, attr: str) -> Path | None:
    """The attribute file, or None if the driver doesn't offer it."""
    target = directory / attr
    try:
        # lstat: the battery directory is a symlink in sysfs, the file must not be.
        st = os.lstat(target)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or not st.st_mode & stat.S_IWUSR:
        raise RequestError(f"{directory.name}: {attr} is not a writable file")
    return target


def require_attr(directory: Path, attr: str) -> Path:
    target = attr_path(directory, attr)
    if target is None:
        raise RequestError(f"{directory.name} has no {attr}")
    return target


def check_limits(start: object, end: object) -> Limits:
    def is_int(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    if not is_int(end) or not 1 <= end <= 100:
        raise RequestError(f"stop threshold must be a whole number from 1 to 100, not {end!r}")
    if start is not None:
        if not is_int(start) or not 0 <= start <= 99:
            raise RequestError(
                f"start threshold must be a whole number from 0 to 99, not {start!r}"
            )
        if start >= end:
            raise RequestError(f"start threshold ({start}) must be below stop threshold ({end})")
    return Limits(start, end)


# --- sysfs writes -----------------------------------------------------------


def write_attr(target: Path, value: str) -> None:
    try:
        # O_TRUNC is what shell redirection uses; sysfs ignores it, regular files need it.
        fd = os.open(target, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
        try:
            os.write(fd, value.encode())
        finally:
            os.close(fd)
    except OSError as exc:
        raise RequestError(
            f"{target.parent.name}: writing {value} to {target.name} failed: {exc.strerror or exc}"
        ) from None


def read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def limit_writes(current_end: int, limits: Limits) -> list[tuple[str, int]]:
    """The (attribute, value) writes that set ``limits`` without an invalid step.

    Drivers reject a start threshold above the current stop threshold, and a
    stop threshold below the current start threshold. Some (dell-laptop) also
    enforce a minimum distance, by silently changing the value. Writing the
    stop first when it goes up, and last when it goes down, keeps the distance
    between the two at least as large as the old or the new one at every step.
    """
    if limits.start is None:
        return [(END, limits.end)]
    if limits.end > current_end:
        return [(END, limits.end), (START, limits.start)]
    return [(START, limits.start), (END, limits.end)]


def set_limits(root: Path, battery: object, start: object, end: object) -> None:
    """Write both thresholds; if the second write fails, undo the first."""
    directory = check_battery(root, battery)
    limits = check_limits(start, end)
    end_path = require_attr(directory, END)
    paths = {END: end_path}
    if limits.start is not None:
        paths[START] = require_attr(directory, START)
    before = {attr: read_int(path) for attr, path in paths.items()}
    current_end = 100 if before[END] is None else before[END]
    written = []
    try:
        for attr, value in limit_writes(current_end, limits):
            write_attr(paths[attr], str(value))
            written.append(attr)
    except RequestError as exc:
        for attr in reversed(written):
            _undo(paths[attr], before[attr], exc)
        raise


def _undo(target: Path, value: int | None, cause: RequestError) -> None:
    """Write the old ``value`` back after ``cause``, or say that it didn't work."""
    if value is None:
        raise RequestError(f"{cause}; the old {target.name} is unknown, so it stays changed")
    try:
        write_attr(target, str(value))
    except RequestError as exc:
        raise RequestError(f"{cause}; undoing the change failed too: {exc}") from None


def parse_choices(text: str) -> tuple[list[str], str | None]:
    """Parse ``auto [inhibit-charge] force-discharge`` into names and the active one."""
    names, active = [], None
    for token in text.split():
        if token.startswith("[") and token.endswith("]"):
            token = token[1:-1]
            active = token
        names.append(token)
    return names, active


def set_behaviour(root: Path, battery: object, value: object) -> None:
    directory = check_battery(root, battery)
    target = require_attr(directory, BEHAVIOUR)
    try:
        choices, _ = parse_choices(target.read_text())
    except OSError as exc:
        raise RequestError(f"cannot read {BEHAVIOUR}: {exc.strerror or exc}") from None
    if not isinstance(value, str) or value not in choices:
        raise RequestError(f"{directory.name}: {value!r} is not one of {', '.join(choices)}")
    write_attr(target, value)


# --- boot persistence -------------------------------------------------------


def render_unit(root: Path, saved: dict[str, Limits], behaviour: set[str]) -> str:
    """A oneshot unit that restores ``saved`` at boot.

    One ExecStart per write, so the journal names the write that failed. The
    "-" lets the unit go on after a failure: a missing battery must not keep the
    others from being limited, nor a rejected start threshold leave the stop at
    100. The checks at the end make the unit fail if a stop isn't in force.

    The stop threshold is first raised to 100, which makes every following write
    valid whatever the firmware kept. Batteries in ``behaviour`` also get their
    charge behaviour reset, so a paused or forced discharge never outlives a
    reboot. Names and numbers are validated before they get here.
    """
    lines = [
        "# Managed by Charge Control. Change it in the app, or delete this file",
        "# and run: systemctl daemon-reload",
    ]
    lines += [_saved_line(name, saved[name]) for name in sorted(saved)]
    lines += [
        "",
        "[Unit]",
        "Description=Restore battery charge limits (Charge Control)",
        "",
        "[Service]",
        "Type=oneshot",
        "RemainAfterExit=yes",
    ]
    for name in sorted(saved):
        limits = saved[name]
        writes = [(END, "100")]
        if limits.start is not None:
            writes.append((START, str(limits.start)))
        writes.append((END, str(limits.end)))
        if name in behaviour:
            writes.append((BEHAVIOUR, BEHAVIOUR_DEFAULT))
        for attr, value in writes:
            lines.append(f"ExecStart=-/bin/sh -c 'echo {value} > {root / name / attr}'")
    for name in sorted(saved):
        lines.append(f"ExecStart=/bin/sh -c 'grep -qx {saved[name].end} {root / name / END}'")
    lines += ["", "[Install]", "WantedBy=multi-user.target", ""]
    return "\n".join(lines)


def _saved_line(name: str, limits: Limits) -> str:
    start = "" if limits.start is None else f" start={limits.start}"
    return f"{SAVED_PREFIX} {name}{start} end={limits.end}"


def parse_unit(text: str) -> dict[str, Limits]:
    """The limits recorded in a unit written by :func:`render_unit`."""
    saved = {}
    for line in text.splitlines():
        if not line.startswith(SAVED_PREFIX):
            continue
        match = SAVED_LINE.fullmatch(line[len(SAVED_PREFIX) :].strip())
        if match:
            start = match["start"]
            saved[match["name"]] = Limits(int(start) if start else None, int(match["end"]))
    return saved


def systemctl(command: str, *args: str) -> None:
    argv = [command, *args]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=SYSTEMCTL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RequestError(f"{' '.join(argv)} failed: {exc}") from None
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise RequestError(f"{' '.join(argv)} failed: {detail}")


def persist(root: Path, unit_dir: Path, command: str, limits: object) -> None:
    if not isinstance(limits, dict) or not limits:
        raise RequestError("limits must be a non-empty object of battery names")
    unit = unit_dir / UNIT_NAME
    try:
        old_text = unit.read_text()
    except OSError:
        old_text = ""
    old = parse_unit(old_text)
    saved, behaviour = {}, set()
    for name, entry in limits.items():
        check_name(name)
        if not isinstance(entry, dict):
            raise RequestError(f"{name}: limits must be an object")
        checked = check_limits(entry.get("start"), entry.get("end"))
        if old.get(name) == checked and not (root / name).exists():
            # A saved battery that is taken out right now: keep its entry as it was.
            saved[name] = checked
            if f"{root / name / BEHAVIOUR}'" in old_text:
                behaviour.add(name)
            continue
        directory = check_battery(root, name)
        require_attr(directory, END)
        if checked.start is not None:
            require_attr(directory, START)
        if attr_path(directory, BEHAVIOUR) is not None:
            behaviour.add(name)
        saved[name] = checked
    tmp = unit.with_name(f".{UNIT_NAME}.tmp")
    try:
        tmp.write_text(render_unit(root, saved, behaviour))
        tmp.chmod(0o644)
        tmp.replace(unit)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise RequestError(f"cannot write {unit}: {exc.strerror or exc}") from None
    systemctl(command, "daemon-reload")
    systemctl(command, "enable", UNIT_NAME)


def unpersist(unit_dir: Path, command: str) -> None:
    unit = unit_dir / UNIT_NAME
    if not unit.exists():
        return
    systemctl(command, "disable", UNIT_NAME)
    try:
        unit.unlink()
    except OSError as exc:
        raise RequestError(f"cannot remove {unit}: {exc.strerror or exc}") from None
    systemctl(command, "daemon-reload")


# --- protocol ---------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    sysfs: Path = DEFAULT_SYSFS
    unit_dir: Path = DEFAULT_UNIT_DIR
    systemctl: str = DEFAULT_SYSTEMCTL


def handle(config: Config, request: object) -> dict:
    req_id = request.get("id") if isinstance(request, dict) else None
    try:
        if not isinstance(request, dict):
            raise RequestError("request must be a JSON object")
        op = request.get("op")
        if op == "set_limits":
            set_limits(config.sysfs, request.get("battery"), request.get("start"), request["end"])
        elif op == "set_behaviour":
            set_behaviour(config.sysfs, request.get("battery"), request.get("value"))
        elif op == "persist":
            persist(config.sysfs, config.unit_dir, config.systemctl, request.get("limits"))
        elif op == "unpersist":
            unpersist(config.unit_dir, config.systemctl)
        else:
            raise RequestError(f"unknown operation: {op!r}")
    except KeyError as exc:
        return {"id": req_id, "ok": False, "error": f"missing field {exc}"}
    except RequestError as exc:
        return {"id": req_id, "ok": False, "error": str(exc)}
    return {"id": req_id, "ok": True}


def serve(config: Config, stdin: TextIO, stdout: TextIO) -> None:
    def send(obj: dict) -> None:
        stdout.write(json.dumps(obj) + "\n")
        stdout.flush()

    send({"ready": True})
    for line in stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            send({"id": None, "ok": False, "error": "malformed JSON"})
            continue
        send(handle(config, request))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # For tests only: the real paths are fixed.
    parser.add_argument("--sysfs", type=Path, default=DEFAULT_SYSFS, help=argparse.SUPPRESS)
    parser.add_argument("--unit-dir", type=Path, default=DEFAULT_UNIT_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--systemctl", default=DEFAULT_SYSTEMCTL, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    serve(Config(args.sysfs, args.unit_dir, args.systemctl), sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
