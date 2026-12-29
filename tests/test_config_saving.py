"""Saving config.yaml: a cut-off save, a save that fails, and values that are
only for this run."""

import os

import pytest

from agent.config import Config, SaveError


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


def test_a_setting_that_could_not_be_saved_is_not_kept(saved, monkeypatch):
    monkeypatch.setattr(os, "replace", cut_off)
    saved.set("network.port", 9000)
    saved.set("server.name", "New name")
    saved.for_server("main").set("backups.keep_daily", 1)
    with pytest.raises(SaveError, match="nothing was changed"):
        saved.save()
    assert saved.network.port == 8000
    assert saved.server.name == "Home"
    assert saved.for_server("main").backups.keep_daily == 7


def test_a_server_that_could_not_be_saved_is_not_on_the_list(saved, monkeypatch):
    saved.add_server({"id": "two", "directory": "D:/Two"})
    monkeypatch.setattr(os, "replace", cut_off)
    with pytest.raises(SaveError):
        saved.save()
    assert saved.server_ids == ["main"]


def test_an_app_is_told_when_its_setting_could_not_be_saved(client, config, monkeypatch):
    from .conftest import PASSWORD

    login = client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"
    before = config.thresholds.ram_percent
    monkeypatch.setattr("agent.config.write_file", cut_off)
    answer = client.put("/api/settings", json={"updates": {"thresholds.ram_percent": 71}})
    assert answer.status_code == 500
    assert "nothing was changed" in answer.json()["detail"]
    assert config.thresholds.ram_percent == before
