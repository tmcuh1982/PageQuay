"""Offline migration checks: no actual launchd, network, or user-data changes."""

import argparse
import importlib.util
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from pagequay.settings import Settings

SPEC = importlib.util.spec_from_file_location(
    "migration", Path(__file__).resolve().parents[1] / "scripts/migrate_macos.py"
)
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "uv.lock").write_text("lock")
    (source / "pyproject.toml").write_text("project")
    (source / "scripts").mkdir()
    (source / "scripts/start.sh").write_text("#!/bin/zsh\n")
    (source / "scripts/start.sh").chmod(0o755)
    (source / ".venv/bin").mkdir(parents=True)
    (source / ".venv/bin/python").touch()
    (source / ".env").write_text('CUSTOM_VALUE="keep me"\nPQ_PORT=19999\n')
    data = tmp_path / "old data"
    (data / "profiles/p1").mkdir(parents=True)
    (data / "artifacts").mkdir()
    (data / "profiles/p1/Cookies").write_bytes(b"private cookies")
    (data / "profiles/p1/SingletonLock").symlink_to("old-host-123")
    (data / "profiles/p1/RunningChromeVersion").symlink_to("previous-build")
    (data / "artifacts/item").write_bytes(b"original content")
    with sqlite3.connect(data / "pagequay.sqlite3") as connection:
        connection.execute("CREATE TABLE jobs (status TEXT)")
        connection.execute("CREATE TABLE sample (secret TEXT)")
        connection.execute("INSERT INTO sample VALUES ('retained')")
    (data / "local-api.json").write_text('{"api_port": 19876, "admin_port": 19875}')
    binary = source / "bin/obscura-0.2.9"
    binary.parent.mkdir()
    binary.write_bytes(b"synthetic executable")
    binary.chmod(0o700)
    settings = Settings(data_dir=data).model_dump(mode="json")
    settings["obscura_executable"] = str(binary)
    monkeypatch.setattr(migration, "PLIST", tmp_path / "missing.plist")
    monkeypatch.setattr(migration.subprocess, "check_output", lambda *a, **k: json.dumps(settings))
    monkeypatch.setattr(
        migration.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="")
    )
    target = tmp_path / "transfer"
    migration.export_bundle(argparse.Namespace(source=source, config_source=None, bundle=target))
    return target


def test_export_preserves_data_and_omits_environment(bundle):
    assert not (bundle / "code/.venv").exists()
    assert (bundle / "config.env").read_text().startswith("CUSTOM_VALUE=")
    assert (bundle / "data/artifacts/item").read_bytes() == b"original content"
    assert (bundle / "data/profiles/p1/SingletonLock").is_symlink()
    manifest = json.loads((bundle / "manifest.json").read_text())
    files = migration.inventory(bundle)
    files.pop("manifest.json")
    assert files == manifest["files"]
    assert (bundle.stat().st_mode & 0o777) == 0o700
    assert ((bundle / "settings.json").stat().st_mode & 0o777) == 0o600


def prepare_restore(bundle, tmp_path, monkeypatch):
    home = tmp_path / "new home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(
        migration, "PLIST", home / "Library/LaunchAgents/local.pagequay.gateway.plist"
    )
    monkeypatch.setattr(migration.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(migration.shutil, "which", lambda name: "/fake/uv")
    calls = []
    monkeypatch.setattr(migration, "run", lambda args, **kwargs: calls.append(args))
    monkeypatch.setattr(
        migration.subprocess,
        "check_output",
        lambda args, **kwargs: "arm64\n" if "platform.machine" in str(args) else "19875 19876\n",
    )

    class Ready:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def open(self, url, **kwargs):
            assert url == "http://127.0.0.1:19876/health/ready"
            return self

    monkeypatch.setattr(migration.urllib.request, "build_opener", lambda *a: Ready())
    args = argparse.Namespace(bundle=bundle, tailnet_host="new-mac.example.ts.net")
    return home, calls, args


def test_restore_rewrites_configuration_and_launchagent(bundle, tmp_path, monkeypatch):
    home, calls, args = prepare_restore(bundle, tmp_path, monkeypatch)
    migration.restore_bundle(args)
    runtime = home / "Library/Application Support/PageQuayService"
    data = home / "Library/Application Support/PageQuay"
    restored = Settings(_env_file=runtime / ".env")
    assert restored.data_dir == data
    assert restored.allowed_hosts == ["127.0.0.1", "localhost", "new-mac.example.ts.net"]
    assert restored.policy == Settings().policy
    assert str(runtime / "bin/obscura") in (runtime / ".env").read_text()
    assert (runtime / "bin/obscura").read_bytes() == b"synthetic executable"
    assert not (data / "profiles/p1/RunningChromeVersion").is_symlink()
    assert 'CUSTOM_VALUE="keep me"' in (runtime / ".env").read_text()
    assert not (data / "profiles/p1/SingletonLock").is_symlink()
    assert (data / "profiles/p1/Cookies").read_bytes() == b"private cookies"
    with sqlite3.connect(data / "pagequay.sqlite3") as connection:
        assert connection.execute("SELECT secret FROM sample").fetchone() == ("retained",)
    agent = migration.plistlib.loads(migration.PLIST.read_bytes())
    assert agent["WorkingDirectory"] == str(runtime)
    assert agent["ProgramArguments"][0] == str(runtime / ".venv/bin/python")
    assert agent["RunAtLoad"] is True
    assert any(call[:2] == ["launchctl", "bootstrap"] for call in calls)
    assert any(call[:3] == ["uv", "sync", "--frozen"] for call in calls)
    with pytest.raises(RuntimeError, match="destination existante"):
        migration.restore_bundle(args)


def test_tampering_refused_before_destination_creation(bundle, tmp_path, monkeypatch):
    home, calls, args = prepare_restore(bundle, tmp_path, monkeypatch)
    (bundle / "data/artifacts/item").write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="SHA-256"):
        migration.restore_bundle(args)
    assert not (home / "Library/Application Support").exists()
    assert not calls


def test_export_refuses_open_data(tmp_path, monkeypatch):
    source = tmp_path / "source"
    (source / ".venv/bin").mkdir(parents=True)
    (source / ".venv/bin/python").touch()
    (source / "uv.lock").touch()
    data = tmp_path / "data"
    data.mkdir()
    with sqlite3.connect(data / "pagequay.sqlite3") as connection:
        connection.execute("CREATE TABLE jobs (status TEXT)")
    monkeypatch.setattr(migration, "PLIST", tmp_path / "absent")
    monkeypatch.setattr(
        migration.subprocess, "check_output", lambda *a, **k: json.dumps({"data_dir": str(data)})
    )
    monkeypatch.setattr(
        migration.subprocess,
        "run",
        lambda args, **k: (
            SimpleNamespace(returncode=0, stdout="123")
            if "lsof" in str(args)
            else SimpleNamespace(returncode=1, stdout="")
        ),
    )
    monkeypatch.setattr(migration.time, "sleep", lambda seconds: None)
    target = tmp_path / "export"
    with pytest.raises(RuntimeError, match="encore utilisées"):
        migration.export_bundle(
            argparse.Namespace(source=source, config_source=None, bundle=target)
        )
    assert not target.exists()


def test_prepare_uses_installed_package_without_configuration_or_user_data(
    bundle, tmp_path, monkeypatch
):
    source = tmp_path / "source"
    package = source / "src/pagequay"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("installed = True")
    (source / "rollback").mkdir()
    (source / "rollback/old.env").write_text("secret")
    kit = tmp_path / "kit"
    migration.prepare_kit(argparse.Namespace(source=None, config_source=source, bundle=kit))
    metadata = json.loads((kit / "preparation.json").read_text())
    assert (metadata["admin_port"], metadata["api_port"]) == (19875, 19876)
    assert (kit / "code/src/pagequay/__init__.py").read_text() == "installed = True"
    assert (kit / "code/bin/obscura").is_file()
    assert not any(
        (kit / path).exists()
        for path in ["code/.env", "code/rollback", "data", "settings.json", "config.env"]
    )
    migration.manifest_check(kit)
    _, calls, args = prepare_restore(kit, tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="export à froid"):
        migration.restore_bundle(args)
    assert not calls


def test_active_jobs_block_before_service_stop(bundle, tmp_path, monkeypatch):
    source = tmp_path / "source"
    with sqlite3.connect(tmp_path / "old data/pagequay.sqlite3") as conn:
        conn.execute("INSERT INTO jobs VALUES ('waiting_for_human')")
    monkeypatch.setattr(migration, "run", lambda *a, **k: pytest.fail("Service arrêté"))
    with pytest.raises(RuntimeError, match="Jobs actifs"):
        migration.export_bundle(
            argparse.Namespace(source=source, config_source=None, bundle=tmp_path / "cold")
        )
