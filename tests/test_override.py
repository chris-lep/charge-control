from pathlib import Path

from chargecontrol.helper import Limits
from chargecontrol.override import OverrideStore, boot_id


def test_remember_keeps_first_and_survives_restart(tmp_path: Path):
    store = OverrideStore(tmp_path, "boot1")
    store.remember("BAT0", Limits(75, 80))
    store.remember("BAT0", Limits(0, 100))  # second press must not lose the original
    assert OverrideStore(tmp_path, "boot1").get("BAT0") == Limits(75, 80)
    store.forget("BAT0")
    assert OverrideStore(tmp_path, "boot1").get("BAT0") is None


def test_old_boots_are_deleted(tmp_path: Path):
    OverrideStore(tmp_path, "old").remember("BAT0", Limits(None, 80))
    store = OverrideStore(tmp_path, "new")
    assert store.get("BAT0") is None
    assert not (tmp_path / "override-old.json").exists()


def test_corrupt_file_is_ignored(tmp_path: Path):
    (tmp_path / "override-b.json").write_text("{nope")
    assert OverrideStore(tmp_path, "b").get("BAT0") is None


def test_no_file_without_override(tmp_path: Path):
    OverrideStore(tmp_path / "cache", "b").forget("BAT0")
    assert not (tmp_path / "cache").exists()


def test_boot_id(tmp_path: Path):
    path = tmp_path / "boot_id"
    path.write_text("abc\n")
    assert boot_id(path) == "abc"
