"""Debounced, offline automatic investigations using read-only host samples."""

import json
import logging
import os
import sqlite3
import time
import urllib.request
from uuid import uuid4

from . import history
from .agent import investigate
from .linux import SERVICES, Linux

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
 name TEXT PRIMARY KEY, failures INTEGER, incident TEXT, updated INTEGER
);
"""


def signals(sample):
    if not sample:
        return {"collector": True}
    flags = {"collector": False}
    if "website" in sample:
        flags["website"] = not sample["website"]
    for code, row in sample["units"].items():
        flags[code] = row["service"] != "active"
    for key in ("cpu", "disk", "memory"):
        flags[key] = sample["host"][key] >= 90
    return flags


def tick(conn: sqlite3.Connection, sample, now=None):
    now = int(time.time()) if now is None else now
    if sample:
        history.capture(conn, uuid4().hex, sample["host"])
    for name, bad in signals(sample).items():
        count, incident = conn.execute(
            "SELECT failures,incident FROM alerts WHERE name=?", (name,)
        ).fetchone() or (0, None)
        count = count + 1 if bad else 0
        if count >= 2 and not incident:
            incident = uuid4().hex
            unit = SERVICES[name][1] if name in SERVICES else "nginx.service"
            if name in SERVICES:
                report = investigate("failed service", Linux(unit))
                label = unit
            else:
                report = {
                    "evidence": sample["host"] if sample else {},
                    "tags": [name],
                    "analysis": {
                        "hypothesis": "No fresh host telemetry"
                        if not sample
                        else "Website failed the local HTTP check on port 8081"
                        if name == "website"
                        else f"{name} at or above 90% for consecutive samples",
                        "next_check": "Check the collector service."
                        if not sample
                        else "Review the latest build and inspect the website container."
                        if name == "website"
                        else "Compare recent host metrics before intervention.",
                    },
                }
                label = "host"
            history.save(conn, incident, label, report)
            conn.executemany(
                "INSERT INTO events VALUES(?,?,?)",
                [
                    (incident, now, "detected:" + name),
                    (incident, now, "completed:offline"),
                ],
            )
        elif not bad and incident:
            conn.execute(
                "INSERT INTO events VALUES(?,?,?)", (incident, now, "resolved:" + name)
            )
            incident = None
        conn.execute(
            "INSERT OR REPLACE INTO alerts VALUES(?,?,?,?)",
            (name, count, incident, now),
        )


def active(conn):
    return [
        {"name": k, "id": i, "last_seen": t}
        for k, i, t in conn.execute(
            "SELECT name,incident,updated FROM alerts WHERE incident IS NOT NULL ORDER BY name"
        )
    ]


def metrics(sample):
    rows = [f"opspilot_collector_up {int(bool(sample))}"]
    if sample:
        for name in ("cpu", "memory", "disk"):
            rows.append(
                f'opspilot_usage_percent{{resource="{name}"}} {float(sample["host"][name])}'
            )
        if "website" in sample:
            rows.append(f"opspilot_website_up {int(sample['website'])}")
        for code, row in sample["units"].items():
            rows.append(
                f'opspilot_unit_up{{service="{code}"}} {int(row["service"] == "active")}'
            )
    return "\n".join(rows) + "\n"


def send_log(alerts):
    if os.getenv("ENABLE_LOKI") != "1":
        return
    event = json.dumps({"active": [a["name"] for a in alerts], "count": len(alerts)})
    payload = {
        "streams": [
            {"stream": {"job": "opspilot"}, "values": [[str(time.time_ns()), event]]}
        ]
    }
    request = urllib.request.Request(
        "http://loki:3100/loki/api/v1/push",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=2):
            pass
    except OSError:
        logging.getLogger("uvicorn.error").warning("Loki unavailable")
