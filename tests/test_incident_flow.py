import json
import sqlite3
import time
from contextlib import closing

from fastapi.testclient import TestClient

from app import agent, linux, monitor
from app.main import create_app


def test_detection_advisory_fallback_and_resolution(tmp_path, monkeypatch):
    """Replay a failure without systemctl, network access, or a model key."""
    db_path = tmp_path / "audit.sqlite"
    feed = tmp_path / "sample.json"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("HOST_SAMPLE", str(feed))
    monkeypatch.setenv("OPERATOR_TOKEN", "t" * 40)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("ENABLE_RESTART", "1")
    data = {
        "ts": time.time(),
        "website": True,
        "host": {"cpu": 6, "disk": 45, "memory": 30, "processes": []},
        "units": {
            code: {"service": "active", "logs": {"error": 0}} for code in linux.SERVICES
        },
    }
    data["units"]["web"]["service"] = "failed"
    feed.write_text(json.dumps(data))
    client = TestClient(create_app())
    client.headers["Authorization"] = "Bearer " + "t" * 40
    assert client.get("/history").json()["alerts"] == []

    def tick():
        with closing(sqlite3.connect(db_path)) as db, db:
            monitor.tick(db, linux.load_sample())

    tick()
    tick()
    tick()
    history = client.get("/history").json()
    assert len(history["alerts"]) == len(history["incidents"]) == 1
    first = history["alerts"][0]
    assert first["name"] == "web"
    assert first["id"] == history["incidents"][0]["id"]

    def send(status):
        response = client.post(
            "/internal/alerts",
            json={
                "status": status,
                "groupLabels": {"alertname": "UnitDown"},
                "extra": "private",
            },
        )
        assert response.status_code == 200

    send("firing")

    def advisory(key, model, state, remaining):
        assert state["evidence"]["service"] == "failed"
        return [], {"hypothesis": "Unit failure", "next_check": "Review journal counts"}

    monkeypatch.setattr(agent, "consult", advisory)

    def investigate():
        return client.post(
            "/investigations", json={"target": "web", "problem": "failed service"}
        ).json()

    report = investigate()
    assert report["mode"] == "ai" and report["proposal"] is None

    def outage(*args):
        raise ValueError("offline")

    monkeypatch.setattr(agent, "consult", outage)
    fallback = investigate()
    assert fallback["mode"] == "offline"
    assert (
        client.post(
            "/investigations/" + fallback["id"] + "/decision", json={"approve": True}
        ).status_code
        == 403
    )
    data["units"]["web"]["service"] = "active"
    feed.write_text(json.dumps(data))
    tick()
    send("resolved")
    result = client.get("/history").json()
    assert not result["alerts"]
    assert [n["event"] for n in result["notifications"]] == [
        "alertmanager:resolved:UnitDown",
        "alertmanager:firing:UnitDown",
    ]
    assert "private" not in json.dumps(result)
    audit = client.get("/investigations/" + first["id"] + "/audit").json()
    assert [e["event"] for e in audit] == [
        "detected:web",
        "completed:offline",
        "resolved:web",
    ]
    with (
        closing(sqlite3.connect(db_path)) as source,
        closing(sqlite3.connect(tmp_path / "copy.db")) as backup,
        closing(sqlite3.connect(tmp_path / "restored.db")) as restored,
    ):
        source.backup(backup)
        backup.backup(restored)
        assert restored.execute("pragma integrity_check").fetchone() == ("ok",)
        assert restored.execute("select count(*) from summaries").fetchone() == (3,)
        assert restored.execute(
            "select count(*) from events where event='resolved:web'"
        ).fetchone() == (1,)
