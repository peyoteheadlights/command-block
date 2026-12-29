"""Saving config.yaml: a cut-off save, a save that fails, and values that are
only for this run."""

import os

import pytest
import yaml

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


def test_values_from_the_environment_are_never_written_to_the_file(saved, tmp_path, monkeypatch):
    monkeypatch.setenv("MCSC_HOST", "100.64.0.1")
    monkeypatch.setenv("MCSC_PORT", "9999")
    monkeypatch.setenv("MCSC_SERVER_DIR", "D:/Other")
    monkeypatch.setenv("MCSC_DATA_DIR", str(tmp_path / "data"))
    config = Config.load(saved.source, env_file=tmp_path / "missing.env")
    assert (config.network.host, config.network.port) == ("100.64.0.1", 9999)
    assert config.server.directory == "D:/Other"
    config.set("server.name", "New name")
    config.save()
    written = yaml.safe_load(saved.source.read_text(encoding="utf-8"))
    assert written["server"]["name"] == "New name"
    assert written["server"]["directory"] == "C:/Minecraft"
    assert written["network"]["host"] == saved.network.host
    assert written["network"]["port"] == 8000
    assert written["paths"]["data_dir"] == ""
    assert config.network.port == 9999  # still used until the agent stops


def test_a_setting_changed_over_the_environment_is_written(saved, tmp_path, monkeypatch):
    monkeypatch.setenv("MCSC_PORT", "9999")
    config = Config.load(saved.source, env_file=tmp_path / "missing.env")
    config.set("network.port", 8100)
    config.save()
    assert yaml.safe_load(saved.source.read_text(encoding="utf-8"))["network"]["port"] == 8100


def test_command_line_choices_are_only_for_this_run(saved):
    saved.override("network.port", 9999)
    saved.override("tls.enabled", False)
    saved.override("network.port", 9998)
    saved.set("server.name", "New name")
    saved.save()
    written = yaml.safe_load(saved.source.read_text(encoding="utf-8"))
    assert (written["network"]["port"], written["tls"]["enabled"]) == (8000, True)
    assert (saved.network.port, saved.tls_enabled) == (9998, False)
