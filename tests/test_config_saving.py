"""Saving config.yaml: a cut-off save, a save that fails, and values that are
only for this run."""

import os

import pytest

from agent.config import Config


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """A config read from a real file on disk."""
    for key in ("MCSC_HOST", "MCSC_PORT", "MCSC_SERVER_DIR", "MCSC_DATA_DIR"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "config.yaml"
    path.write_text(
        "server: {name: Home, directory: C:/Minecraft}\nnetwork: {port: 8000}\n", encoding="utf-8"
    )
    return Config.load(path, env_file=tmp_path / "missing.env")


def cut_off(*_args):
    raise OSError("the disk stopped")


def test_a_save_that_is_cut_off_leaves_the_old_file_whole(saved, monkeypatch):
    before = saved.source.read_bytes()
    saved.set("network.port", 9000)
    monkeypatch.setattr(os, "fsync", cut_off)
    with pytest.raises(Exception, match="the disk stopped"):
        saved.save()
    assert saved.source.read_bytes() == before
    left = {path.name for path in saved.source.parent.iterdir()}
    assert left <= {"config.yaml", "config.yaml.original", "config.yaml.bak"}
