import base64
import json
import subprocess
import sys

import pytest

from deployment import service


def test_tunnel_key(tmp_path, monkeypatch):
    auth = tmp_path / "keys"
    auth.write_bytes(b"existing")
    monkeypatch.setattr(service, "AUTH", auth)
    line = service.key_line(
        base64.b64encode(b"ssh-ed25519 AAAA opspilot-tunnel").decode()
    )
    assert (
        b'permitopen="127.0.0.1:18715"' in line and b'command="/usr/bin/false"' in line
    )
    service.authorize(line)
    service.authorize(line)
    assert auth.read_bytes().splitlines() == [b"existing", line]
    with pytest.raises(ValueError):
        service.key_line(base64.b64encode(b"ssh-ed25519 AAAA other").decode())


def test_lab(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "HOME", tmp_path)
    monkeypatch.setattr(service, "CONFIG", tmp_path / "settings.json")
    for name in ["lab-first", "lab-second"]:
        folder = tmp_path / "opspilot-ai" / name
        (folder / ".venv/bin").mkdir(parents=True)
        (folder / ".venv/bin/python").touch()
        (folder / "audit.sqlite").touch()
    first = tmp_path / "opspilot-ai/lab-first"
    (first / "dashboard.sqlite").touch()
    assert service.lab() == first
    assert "NoNewPrivileges=yes" in service.unit_text(first)
    service.write(service.CONFIG, json.dumps({"lab": str(folder)}).encode())
    assert service.lab() == folder


def test_rollback(tmp_path, monkeypatch):
    for name in ("CONFIG", "ROOT", "ARCHIVE", "UNIT"):
        monkeypatch.setattr(service, name, tmp_path / name)
    service.CONFIG.write_text(json.dumps({"lab": str(tmp_path), "token": "test"}))
    service.ARCHIVE.write_bytes(b"v1")
    service.UNIT.write_text("# Managed by OpsPilot\nv1")
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").touch()
    source = tmp_path / "v2"
    source.write_bytes(b"v2")
    monkeypatch.setattr(sys, "argv", [str(source)])
    monkeypatch.setattr(service, "service", lambda *args: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: None)

    def fail(token):
        raise RuntimeError("failed check")

    monkeypatch.setattr(service, "verify", fail)
    monkeypatch.setattr(service.re, "fullmatch", lambda *a: True)
    with pytest.raises(RuntimeError, match="failed check"):
        service.install(base64.b64encode(b"ssh-ed25519 AAAA opspilot-tunnel").decode())
    assert service.ARCHIVE.read_bytes() == b"v1"
    assert service.UNIT.read_text().endswith("v1")


def test_ui_update_rollback(tmp_path, monkeypatch):
    for name in ("CONFIG", "ARCHIVE", "UNIT"):
        monkeypatch.setattr(service, name, tmp_path / name)
    service.CONFIG.write_text(json.dumps({"lab": str(tmp_path), "token": "test"}))
    service.ARCHIVE.write_bytes(b"previous")
    service.UNIT.write_text("# Managed by OpsPilot")
    source = tmp_path / "bundle"
    source.write_bytes(b"new")
    monkeypatch.setattr(sys, "argv", [str(source)])
    monkeypatch.setattr(service, "service", lambda *args: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: None)

    def fail(token):
        assert service.ARCHIVE.read_bytes() == b"new"
        raise RuntimeError("failed check")

    monkeypatch.setattr(service, "verify", fail)
    with pytest.raises(RuntimeError, match="failed check"):
        service.update()
    assert service.ARCHIVE.read_bytes() == b"previous"
