"""Client side of the root helper (see helper.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Protocol

HELPER_PATH = Path(__file__).resolve().with_name("helper.py")
CLOSE_TIMEOUT = 2


class WriteError(Exception):
    pass


class Requester(Protocol):
    def request(self, op: str, **fields: Any) -> None: ...


def pkexec_argv() -> list[str]:
    # -I: isolated mode, so root never imports anything from user-writable paths
    # besides the helper script itself.
    return ["pkexec", sys.executable, "-I", str(HELPER_PATH)]


def _kill(proc: subprocess.Popen[str]) -> bool:
    """Kill ``proc``; False if it runs as root, which a user may not kill.

    The real helper then exits by itself, because its stdin is closed.
    """
    try:
        proc.kill()
    except PermissionError:
        return False
    return True


class HelperClient:
    """Talks to one long-lived helper process, so authentication happens once."""

    def __init__(self, argv: list[str] | None = None) -> None:
        self._argv = argv or pkexec_argv()
        self._proc: subprocess.Popen[str] | None = None
        self._next_id = 0

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        """Start the helper; blocks while the polkit password dialog is shown."""
        self.close()
        try:
            proc = subprocess.Popen(
                self._argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise WriteError(f"cannot start helper: {exc}") from None
        line = proc.stdout.readline()
        try:
            ready = json.loads(line).get("ready") if line else False
        except (json.JSONDecodeError, AttributeError):
            ready = False
        if not ready:
            _kill(proc)
            _, err = proc.communicate()  # also closes stdin
            rc = proc.returncode
            detail = (err or "").strip() or f"exit code {rc}"
            if rc in (126, 127):
                detail = "authorization was cancelled or denied"
            raise WriteError(f"helper did not start: {detail}")
        self._proc = proc

    def request(self, op: str, **fields: Any) -> None:
        if not self.running:
            raise WriteError("not authorized (helper is not running)")
        self._next_id += 1
        message = {"id": self._next_id, "op": op, **fields}
        try:
            self._proc.stdin.write(json.dumps(message) + "\n")
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
        except OSError as exc:
            raise WriteError(f"helper connection lost: {exc}") from None
        if not line:
            raise WriteError("helper exited unexpectedly")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise WriteError(reply.get("error", "unknown error"))

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.stdin.close()
            self._proc.wait(timeout=CLOSE_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            if _kill(self._proc):
                self._proc.wait()
        finally:
            for stream in (self._proc.stdout, self._proc.stderr):
                if stream:
                    stream.close()
            self._proc = None
