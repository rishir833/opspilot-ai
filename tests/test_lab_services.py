import subprocess

import pytest

from deployment import lab_services as lab


def test_no_port_takeover(monkeypatch):
    monkeypatch.setattr(lab, "installed", lambda p: False)
    monkeypatch.setattr(lab, "run", lambda *a, **kw: "busy")
    for name in ("nginx", "jenkins"):
        with pytest.raises(RuntimeError, match="Port"):
            lab.setup(name)


def test_docker_no_removal(monkeypatch):
    monkeypatch.setattr(lab, "installed", lambda p: p == "podman-docker")
    with pytest.raises(RuntimeError, match="Nothing removed"):
        lab.setup("docker")


@pytest.mark.parametrize("name", ["docker", "nginx", "jenkins"])
def test_existing_checks(monkeypatch, name):
    calls = []

    def run(*args, **kw):
        calls.append(args)
        return "200"

    monkeypatch.setattr(lab, "installed", lambda p: True)
    monkeypatch.setattr(lab, "run", run)
    assert lab.setup(name).startswith("active")
    assert ("systemctl", "is-active", "--quiet", name + ".service") in calls
    assert not any("dnf" in call for call in calls)


def test_missing_java_repo(monkeypatch):
    monkeypatch.setattr(lab, "installed", lambda p: False)

    def fail(*a, **kw):
        raise subprocess.CalledProcessError(1, "dnf")

    monkeypatch.setattr(lab, "install", fail)
    with pytest.raises(subprocess.CalledProcessError):
        lab.java()
