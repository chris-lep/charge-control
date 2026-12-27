import subprocess
import sys
from pathlib import Path

import pytest
from conftest import read

from chargecontrol import privileged
from chargecontrol.privileged import HELPER_PATH, HelperClient, WriteError, pkexec_argv


def test_pkexec_argv_uses_isolated_helper():
    argv = pkexec_argv()
    assert argv[0] == "pkexec"
    assert argv[2:] == ["-I", str(HELPER_PATH)]
    assert Path(argv[1]).is_absolute()


def test_request_round_trip(client: HelperClient, supply_root: Path):
    client.request("set_limits", battery="BAT0", start=60, end=70)
    assert read(supply_root, "BAT0", "charge_control_end_threshold") == "70"
    with pytest.raises(WriteError, match="no such battery"):
        client.request("set_limits", battery="BAT7", start=60, end=70)
    client.request("set_behaviour", battery="BAT0", value="auto")  # still usable
    client.close()
    assert not client.running


def test_request_without_start_fails():
    with pytest.raises(WriteError, match="not authorized"):
        HelperClient(["true"]).request("unpersist")


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["false"], "exit code 1"),
        ([sys.executable, "-c", "import sys; sys.exit(126)"], "cancelled or denied"),
        (["/nonexistent/binary"], "cannot start helper"),
        ([sys.executable, "-c", "print('hello')"], "did not start"),
    ],
)
def test_start_failures(argv, message):
    helper = HelperClient(argv)
    with pytest.raises(WriteError, match=message):
        helper.start()
    assert not helper.running


def test_helper_that_may_not_be_killed(monkeypatch):
    """A user can't kill the real helper, because it runs as root."""

    def denied(_proc):
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(privileged, "CLOSE_TIMEOUT", 0.1)
    with monkeypatch.context() as patch:
        patch.setattr(subprocess.Popen, "kill", denied)
        with pytest.raises(WriteError, match="did not start"):
            HelperClient([sys.executable, "-c", "print('hello'); input()"]).start()

        script = "import time; print('{\"ready\": true}', flush=True); time.sleep(30)"
        helper = HelperClient([sys.executable, "-c", script])
        helper.start()
        proc = helper._proc
        helper.close()
        assert not helper.running
    proc.kill()
    proc.wait()
