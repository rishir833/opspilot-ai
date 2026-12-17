import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import agent, history, linux, monitor
from app.main import create_app


@pytest.fixture
def sample(tmp_path, monkeypatch):
    path = tmp_path / "sample.json"
    monkeypatch.setenv("HOST_SAMPLE", str(path))
    monkeypatch.setenv("OPERATOR_TOKEN", "t" * 40)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    data = {
        "ts": time.time(),
        "host": {
            "cpu": 1,
            "disk": 20,
            "memory": 35,
            "processes": [{"pid": 11, "name": "sensitive", "memory_pct": 1}],
        },
        "units": {
            code: {"logs": {"error": 1}, "service": "active"} for code in linux.SERVICES
        },
    }
    data["units"]["web"]["service"] = "failed"
    path.write_text(json.dumps(data))
    return data, path


def test_drill(sample):
    data, path = sample
    db = sqlite3.connect(":memory:")
    db.executescript(
        "CREATE TABLE events(id TEXT,ts INTEGER,event TEXT);"
        + history.SCHEMA
        + monitor.SCHEMA
    )
    for t in range(3):
        monitor.tick(db, linux.load_sample(), 100 + t)
        assert len(monitor.active(db)) == int(t > 0)
    alerts = monitor.active(db)
    assert alerts[0]["name"] == "web"
    assert len(history.recent(db)["incidents"]) == 1
    assert "sensitive" not in json.dumps(history.recent(db))
    assert 'opspilot_unit_up{service="web"} 0' in monitor.metrics(data)
    data["units"]["web"]["service"] = "active"
    path.write_text(json.dumps(data))
    monitor.tick(db, linux.load_sample(), 103)
    assert not monitor.active(db)
    assert db.execute(
        "SELECT event FROM events WHERE id=? ORDER BY rowid DESC", (alerts[0]["id"],)
    ).fetchone() == ("resolved:web",)
    for _ in range(2):
        monitor.tick(db, None)
    assert monitor.active(db)[0]["name"] == "collector"
    db.close()


def test_projection(sample):
    data, path = sample
    host = linux.Linux("nginx.service")
    assert host.read("service") == "failed"
    assert host.read("logs") == {"error": 1}
    assert "sensitive" not in json.dumps(
        agent.sanitized({k: host.read(k) for k in linux.TOOLS})
    )
    with pytest.raises(ValueError):
        host.restart()
    data["ts"] -= 120
    path.write_text(json.dumps(data))
    assert linux.load_sample() is None
    with pytest.raises(ValueError):
        host.read("cpu")
    assert monitor.metrics(None).strip() == "opspilot_collector_up 0"


def test_notification(sample):
    client = TestClient(create_app())
    assert client.get("/history").status_code in (401, 403)
    assert client.post("/internal/alerts", json={"status": "shell"}).status_code == 422
    assert client.post(
        "/internal/alerts",
        json={"status": "firing", "groupLabels": {"alertname": "UnitDown"}},
    ).is_success
    client.headers["Authorization"] = "Bearer " + "t" * 40
    assert (
        client.get("/history").json()["notifications"][0]["event"]
        == "alertmanager:firing:UnitDown"
    )
    assert client.get("/metrics").status_code == 200
    assert (
        client.post("/investigations/test/decision", json={"approve": True}).status_code
        == 403
    )
    assert (
        next(s for s in client.get("/services").json() if s["code"] == "web")["status"]
        == "failed"
    )
    assert (
        client.post(
            "/investigations", json={"problem": "web failed", "target": "web"}
        ).json()["mode"]
        == "offline"
    )


def test_web_signal(sample):
    data, _ = sample
    data["website"] = False
    assert monitor.signals(data)["website"]
    assert "opspilot_website_up 0" in monitor.metrics(data)
    assert "website" not in linux.TOOLS
