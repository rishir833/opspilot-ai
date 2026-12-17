import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    id TEXT PRIMARY KEY, ts INTEGER, cpu REAL, memory REAL, disk REAL
);
CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY, content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_id ON events(id);
CREATE INDEX IF NOT EXISTS events_event ON events(event);
"""


def capture(conn: sqlite3.Connection, incident: str, evidence: dict) -> None:
    values = [evidence.get(k) for k in ("cpu", "memory", "disk")]
    conn.execute(
        "INSERT INTO samples VALUES (?,?,?,?,?)",
        (
            incident,
            int(time.time()),
            *(x if isinstance(x, (float, int)) else None for x in values),
        ),
    )
    conn.execute(
        "DELETE FROM samples WHERE rowid <= (SELECT rowid FROM samples ORDER BY rowid DESC LIMIT 1 OFFSET 1440)"
    )


def save(conn: sqlite3.Connection, incident: str, unit: str, report: dict) -> None:
    evidence = report["evidence"]
    capture(conn, incident, evidence)
    summary = {
        "unit": unit,
        "tags": report["tags"],
        "analysis": report["analysis"],
        "metrics": {
            key: evidence.get(key) for key in ("cpu", "memory", "disk", "service")
        },
    }
    conn.execute("INSERT INTO summaries VALUES (?,?)", (incident, json.dumps(summary)))


def recent(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("""
        SELECT e.id,e.ts,e.event,s.content FROM events e
        LEFT JOIN summaries s ON s.id=e.id
        WHERE e.event IN ('completed:ai','completed:offline')
        ORDER BY e.rowid DESC LIMIT 100
    """)
    incidents = [
        {
            "id": i,
            "ts": ts,
            "mode": event.split(":")[1],
            "summary": json.loads(data) if data else None,
        }
        for i, ts, event, data in rows
    ]
    points = conn.execute(
        "SELECT ts,cpu,memory,disk FROM samples ORDER BY rowid DESC LIMIT 60"
    )
    samples = [{"ts": t, "cpu": c, "memory": m, "disk": d} for t, c, m, d in points]
    return {"incidents": incidents, "samples": samples[::-1]}
