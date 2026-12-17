from datetime import datetime

from ops import live_check


def test_expiring_alert_and_resolution():
    sent = []
    now = [1000]

    def advance(sec):
        now[0] += sec

    def observed(status, since):
        return now[0] - since >= (12 if status == "firing" else 60)

    assert live_check.exercise(sent.append, observed, lambda: now[0], advance)
    first, last = [item[0] for item in sent]
    assert first["labels"] == last["labels"]
    assert first["labels"]["severity"] == "test"
    assert datetime.fromisoformat(first["endsAt"]).timestamp() == 1150
    assert datetime.fromisoformat(last["endsAt"]).timestamp() < 1012


def test_timeout_still_resolves():
    sent = []
    assert not live_check.exercise(
        sent.append, lambda *_: False, lambda: 1000, lambda _: None
    )
    assert len(sent) == 2
    assert sent[1][0]["endsAt"] < sent[0][0]["endsAt"]


def test_native_requires_model_and_audit(monkeypatch, tmp_path):
    monkeypatch.setattr(live_check.Path, "home", lambda: tmp_path)
    folder = tmp_path / ".local/share/opspilot"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text('{"key":"test","token":"fixture"}')
    events = []
    report = {
        "id": "0" * 32,
        "mode": "ai",
        "unit": "nginx.service",
        "analysis": {"hypothesis": "healthy", "next_check": "review trends"},
    }
    monkeypatch.setattr(
        live_check, "call", lambda url, *_: events if url.endswith("/audit") else report
    )
    assert not live_check.native()
    events.append({"event": "completed:ai"})
    assert live_check.native()
    report["mode"] = "offline"
    assert not live_check.native()
