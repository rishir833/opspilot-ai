import io
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import yaml

from ops.jenkins import definition
from ops.recover import recover

BASE = Path(__file__).resolve().parents[1]


def test_services():
    services = yaml.safe_load((BASE / "compose.yaml").read_text())["services"]
    assert set(services) == {
        "api",
        "grafana",
        "prometheus",
        "alertmanager",
        "proxy",
        "loki",
    }
    assert all(
        p.startswith("127.0.0.1:")
        for s in services.values()
        for p in s.get("ports", [])
    )
    assert all(
        not s.get("privileged") and "docker.sock" not in str(s)
        for s in services.values()
    )
    for path in (BASE / "ops").rglob("*.yml"):
        assert yaml.safe_load(path.read_text())
    assert "opspilot_unit_up" in (BASE / "ops/rules.yml").read_text()
    assert "OpsPilot" in (BASE / "web/index.html").read_text(encoding="utf8")
    job = ElementTree.fromstring(definition())
    assert job.findtext(".//name") == "*/main"
    assert job.findtext(".//scriptPath") == "Jenkinsfile"


def test_recovery():
    calls = []

    def fake(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout="exited opspilot-web:v1")

    assert "Cancelled" in recover(fake, lambda _: "no")
    assert len(calls) == 1
    assert "Verified" in recover(
        fake, lambda _: "RESTORE", lambda *args, **kwargs: io.BytesIO(b"OpsPilot")
    )
    assert calls[-1] == ["docker", "start", "opspilot-nginx"]
