import sqlite3
from types import SimpleNamespace as Obj

import pytest
from fastapi.testclient import TestClient

from app import agent
from app.linux import Linux
from app.main import create_app


class Host:
    unit = "demo.service"
    status = "failed"
    count = 0

    def read(self, t):
        return {
            "cpu": 92,
            "memory": 10,
            "disk": 20,
            "service": self.status,
            "logs": {"error": 1},
            "processes": [{"name": "PRIVATE", "pid": 42, "memory_pct": 30}],
        }[t]

    def restart(self):
        self.count += 1
        self.status = "active"


@pytest.fixture
def lab(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db"))
    monkeypatch.setenv("OPERATOR_TOKEN", "x" * 32)
    monkeypatch.setenv("ENABLE_RESTART", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    host = Host()
    client = TestClient(
        create_app(host), headers={"Authorization": "Bearer " + "x" * 32}
    )
    return host, client


def incident(c):
    r = c.post("/investigations", json={"problem": "service down"})
    assert r.status_code == 200
    return r.json()


def test_approve(lab):
    h, c = lab
    r = incident(c)
    assert h.count == 0 and r["proposal"]["unit"] == h.unit
    assert "92" in r["analysis"]["hypothesis"]
    route = "/investigations/" + r["id"]
    assert c.post(route + "/decision", json={"approve": "yes"}).status_code == 422
    assert (
        c.post(route + "/decision", json={"approve": True}).json()["status"]
        == "verified"
    )
    assert c.post(route + "/decision", json={"approve": True}).status_code == 409
    assert h.count == 1
    assert c.get(route + "/audit").json()[-1]["event"] == "verified"


@pytest.mark.parametrize("case", ["expired", "rejected", "recovered"])
def test_no_restart(case, lab, tmp_path):
    h, c = lab
    route = "/investigations/" + incident(c)["id"] + "/decision"
    if case == "expired":
        with sqlite3.connect(tmp_path / "db") as db:
            db.execute("UPDATE proposals SET expires=0")
    if case == "recovered":
        h.status = "active"
    result = c.post(route, json={"approve": case != "rejected"})
    assert result.status_code == (409 if case == "expired" else 200)
    assert c.post(route, json={"approve": True}).status_code == 409
    assert h.count == 0


def test_default(lab, monkeypatch):
    h, c = lab
    monkeypatch.delenv("ENABLE_RESTART")
    client = TestClient(create_app(h))
    assert client.post("/investigations", json={"problem": "x"}).status_code in (
        401,
        403,
    )
    client.headers.update(c.headers)
    assert incident(client)["proposal"] is None
    assert (
        client.post("/investigations/x/decision", json={"approve": True}).status_code
        == 403
    )


def test_tools():
    with pytest.raises(ValueError):
        Linux("--help.service")
    with pytest.raises(ValueError):
        Linux("a.service").read("shell")


def test_logs(monkeypatch):
    h = Linux("a.service")
    monkeypatch.setattr(h, "run", lambda *args: "ERROR secret\nTimeout")
    counts = h.read("logs")
    assert counts["error"] == 1 and "secret" not in str(counts)


def test_ai(monkeypatch):
    def create(**kw):
        calls = [
            Obj(type="function", function=Obj(name=n, arguments="{}"))
            for n in ["processes", "logs", "restart"]
        ]
        return Obj(choices=[Obj(message=Obj(tool_calls=calls))])

    def parse(**kw):
        assert "PRIVATE" not in str(kw)
        return Obj(
            choices=[
                Obj(
                    message=Obj(
                        parsed=agent.Analysis(
                            hypothesis="High CPU", next_check="Compare load"
                        )
                    )
                )
            ]
        )

    monkeypatch.setattr(
        agent,
        "OpenAI",
        lambda **kw: Obj(chat=Obj(completions=Obj(create=create, parse=parse))),
    )
    h = Host()
    r = agent.investigate("PRIVATE cpu", h, "fake")
    assert r["analysis"]["hypothesis"] == "High CPU" and r["rounds"] == 2
    assert h.count == 0 and "restart" not in r["evidence"]


def test_failure(monkeypatch):
    def fail(*args):
        raise ValueError("unavailable")

    monkeypatch.setattr(agent, "consult", fail)
    h = Host()
    h.read = fail
    r = agent.investigate("slow", h, "fake")
    assert r["mode"] == "offline" and set(r["evidence"].values()) == {"unavailable"}


def test_unverified(lab):
    h, c = lab
    route = "/investigations/" + incident(c)["id"] + "/decision"
    h.restart = lambda: None
    assert c.post(route, json={"approve": True}).json()["status"] == "unverified"


def test_command_limits(monkeypatch):
    def fake(args, **kwargs):
        assert kwargs["timeout"] == 5 and not kwargs.get("shell")
        assert args[-1] == "demo.service"
        return Obj(stdout="LoadState=loaded\nActiveState=active")

    monkeypatch.setattr("app.linux.subprocess.run", fake)
    assert Linux("demo.service").read("service") == "active"


def test_idle_host_process_memory_labels():
    rows = [
        {"name": "PRIVATE", "pid": 1438, "memory_pct": 5.44},
        {"name": "python", "pid": 2320, "memory_pct": 3.35},
    ]
    assert agent.sanitized({"cpu": 0, "processes": rows, "logs": "unavailable"}) == {
        "cpu": 0,
        "processes": [{"memory_pct": 5.44}, {"memory_pct": 3.35}],
        "logs": "unavailable",
    }


def test_snapshot(lab, monkeypatch):
    _, c = lab
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    assert "Linux overview" in c.get("/").text
    assert (
        c.get("/snapshot", headers={"Authorization": "Bearer bad"}).status_code == 403
    )
    r = c.get("/snapshot")
    assert r.json()["evidence"]["cpu"] == 92 and "fake" not in r.text


def test_journal_reason(monkeypatch):
    import subprocess

    def denied(*args):
        assert "--system" in args
        raise subprocess.CalledProcessError(1, args, stderr="Permission denied SECRET")

    h = Linux("demo.service")
    monkeypatch.setattr(h, "run", denied)
    assert h.read("logs") == {"status": "access_denied"}


def test_missing_journal_is_not_an_ssh_event():
    evidence = {"service": "active", "logs": {"status": "access_denied"}}
    assert agent.sanitized(evidence) == {"service": "active", "logs": "unavailable"}
    assert evidence["logs"]["status"] == "access_denied"
    assert agent.sanitized({"logs": {"denied": 2}})["logs"] == {"denied": 2}


def test_timeline(lab):
    _, c = lab
    assert (
        c.get("/history", headers={"Authorization": "Bearer invalid"}).status_code
        == 403
    )
    assert c.get("/history").json() == {"incidents": [], "samples": []}
    c.get("/snapshot")
    result = c.post("/investigations", json={"problem": "PRIVATE CPU issue"}).json()
    response = c.get("/history")
    data = response.json()
    assert len(data["samples"]) == 2
    row = data["incidents"][0]
    assert row["id"] == result["id"] and row["summary"]["tags"] == ["cpu"]
    assert row["summary"]["analysis"] == result["analysis"]
    assert "PRIVATE" not in response.text and "pid" not in response.text


def test_old_events_and_missing_samples(lab, tmp_path):
    from app.history import capture

    _, c = lab
    c.get("/history")
    with sqlite3.connect(tmp_path / "db") as db:
        db.execute("INSERT INTO events VALUES ('legacy',1,'completed:ai')")
        for n in range(65):
            capture(db, str(n), {"cpu": n, "memory": "unavailable"})
    history = c.get("/history").json()
    assert history["incidents"][0]["summary"] is None
    assert len(history["samples"]) == 60
    assert history["samples"][0]["cpu"] == 5
    assert history["samples"][-1]["memory"] is None


def test_inventory(lab, monkeypatch):
    from app.linux import SERVICES

    _, c = lab

    def show(self, *args):
        assert args[0] == "/usr/bin/systemctl" and args[-1] == self.unit
        if self.unit == "docker.service":
            return "LoadState=not-found\nActiveState=inactive"
        if self.unit == "jenkins.service":
            raise PermissionError
        if self.unit == "nginx.service":
            return "ActiveState=inactive\nLoadState=loaded"
        return "LoadState=loaded\nActiveState=active"

    monkeypatch.setattr(Linux, "run", show)
    assert (
        c.get("/services", headers={"Authorization": "Bearer invalid"}).status_code
        == 403
    )
    items = c.get("/services").json()
    assert len(items) == len(SERVICES)
    states = {x["unit"]: x["status"] for x in items}
    assert states["docker.service"] == "not-found"
    assert states["jenkins.service"] == "unavailable"
    assert states["nginx.service"] == "inactive"
    assert states["sshd.service"] == "active"


def test_targeted_diagnostics(lab, monkeypatch):
    _, c = lab
    seen = []

    def read(self, name):
        seen.append(self.unit)
        return Host().read(name)

    monkeypatch.setattr(Linux, "read", read)
    for bad in ("docker.service", "sshd.service", "--help", "../invalid", ""):
        assert (
            c.post(
                "/investigations", json={"target": bad, "problem": "service failed"}
            ).status_code
            == 422
        )
    assert not seen
    r = c.post(
        "/investigations", json={"target": "docker", "problem": "service failed"}
    ).json()
    assert set(seen) == {"docker.service"}
    assert r["proposal"] is None
    assert (
        c.get("/history").json()["incidents"][0]["summary"]["unit"] == "docker.service"
    )
    assert (
        c.post(
            "/investigations/" + r["id"] + "/decision", json={"approve": True}
        ).status_code
        == 409
    )
