from pathlib import Path

import pytest

from chargecontrol.helper import Limits
from chargecontrol.override import OverrideStore


def test_remember_keeps_first_and_survives_restart(tmp_path: Path):
    store = OverrideStore(tmp_path)
    store.remember("BAT0", Limits(75, 80))
    store.remember("BAT0", Limits(0, 100))  # second press must not lose the original
    assert OverrideStore(tmp_path).get("BAT0") == Limits(75, 80)
    store.forget("BAT0")
    assert OverrideStore(tmp_path).get("BAT0") is None


def test_file_from_0_1_0_is_taken_over(tmp_path: Path):
    """0.1.0 named the file after the boot, and lost the limits at the next one."""
    old = tmp_path / "override-some-boot-id.json"
    old.write_text('{"BAT0": {"start": 75, "end": 80}}')
    assert OverrideStore(tmp_path).get("BAT0") == Limits(75, 80)
    assert not old.exists()
    assert OverrideStore(tmp_path).get("BAT0") == Limits(75, 80)


@pytest.mark.parametrize("text", ["{nope", "[1]", '{"BAT0": 80}', '{"BAT0": {}}'])
def test_corrupt_file_is_ignored(tmp_path: Path, text):
    (tmp_path / "override.json").write_text(text)
    assert OverrideStore(tmp_path).get("BAT0") is None


def test_no_file_without_override(tmp_path: Path):
    OverrideStore(tmp_path / "cache").forget("BAT0")
    assert not (tmp_path / "cache").exists()
