"""One operator-requested model investigation and one short-lived lab alert."""

import json
import os
import time
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def call(url, token=None, payload=None):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(payload).encode() if payload is not None else None
    with client.open(
        urllib.request.Request(url, data=body, headers=headers),
        timeout=100 if url.endswith("/investigations") else 6,
    ) as response:
        data = response.read()
        return json.loads(data) if data.strip() else None


def native():
    config = Path.home() / ".local/share/opspilot/settings.json"
    settings = json.loads(config.read_text())
    if not settings.get("key"):
        raise ValueError("No model configured")
    base = "http://127.0.0.1:18715/investigations"
    result = call(
        base,
        settings["token"],
        {"target": "web", "problem": "Check service health and recent errors"},
    )
    ident = uuid.UUID(result["id"]).hex
    events = call(base + "/" + ident + "/audit", settings["token"])
    return (
        result["mode"] == "ai"
        and result["unit"] == "nginx.service"
        and all(result["analysis"][k].strip() for k in ("hypothesis", "next_check"))
        and result.get("proposal") is None
        and any(e["event"] == "completed:ai" for e in events)
    )


def exercise(send, observed, clock=time.time, pause=time.sleep):
    def stamp(ts):
        return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")

    start = clock()
    alert = {
        "labels": {
            "alertname": "WebsiteDown",
            "service": "opspilot-drill-" + uuid.uuid4().hex,
            "severity": "test",
        },
        "annotations": {"summary": "Synthetic OpsPilot verification. No real outage."},
        "startsAt": stamp(start - 2),
        "endsAt": stamp(start + 150),
    }

    def wait_for(status, since, seconds):
        for _ in range(seconds // 3):
            if observed(status, int(since)):
                return True
            pause(3)
        return False

    try:
        send([dict(alert)])
        fired = wait_for("firing", start, 45)
    finally:
        end = clock()
        send([{**alert, "endsAt": stamp(end - 0.1)}])
    if not fired:
        return False
    print("PASS Alertmanager firing delivered", flush=True)
    return wait_for("resolved", end, 105)


def inside_api():
    am = "http://alertmanager:9093/api/v2/"
    cfg = call(am + "status")["config"]["original"]
    if "webhook_configs" not in cfg or "incidents" not in cfg:
        raise ValueError("Unexpected receiver")
    token = os.environ["OPERATOR_TOKEN"]

    def observed(status, since):
        notifications = call("http://127.0.0.1:8000/history", token)["notifications"]
        return any(
            n["timestamp"] >= since
            and n["event"] == "alertmanager:" + status + ":WebsiteDown"
            for n in notifications
        )

    if call(am + "alerts?filter=alertname%3DWebsiteDown"):
        raise RuntimeError("Active website alert")
    return exercise(lambda items: call(am + "alerts", payload=items), observed)


def run(label, fn):
    try:
        ok = fn()
    except HTTPError as exc:
        print("FAIL", label, "HTTP", exc.code)
        return False
    except (OSError, KeyError, ValueError, TypeError, RuntimeError) as exc:
        print("FAIL", label, type(exc).__name__)
        return False
    print("PASS" if ok else "FAIL", label)
    return ok


if __name__ == "__main__":
    if os.getenv("OPSPILOT_ALERT_DRILL") == "1":
        raise SystemExit(0 if run("Alertmanager resolved delivered", inside_api) else 1)
    raise SystemExit(0 if run("Native AI response and audit", native) else 1)
