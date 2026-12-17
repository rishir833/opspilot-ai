import json
import logging
import os
import secrets
import sqlite3
import subprocess
import threading
import time
from contextlib import asynccontextmanager, closing
from importlib.resources import files
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import history, monitor
from .agent import investigate
from .linux import SERVICES, TOOLS, Linux, inventory, load_sample


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    target: str | None = Field(default=None, max_length=16)
    problem: str = Field(min_length=1, max_length=1500)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: StrictBool


def create_app(host: Linux | None = None) -> FastAPI:
    def sample_loop(stop):
        while not stop.is_set():
            try:
                with closing(db()) as conn, conn:
                    monitor.tick(conn, load_sample())
                    latest = monitor.active(conn)
                monitor.send_log(latest)
            except Exception:
                logging.getLogger("uvicorn.error").exception("Monitor sample failed")
            stop.wait(35)

    @asynccontextmanager
    async def lifespan(api):
        stop = threading.Event()
        if os.getenv("HOST_SAMPLE"):
            worker = threading.Thread(target=sample_loop, args=(stop,), daemon=True)
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if os.getenv("HOST_SAMPLE"):
                worker.join(timeout=4)

    api = FastAPI(title="OpsPilot AI", lifespan=lifespan)
    host = host or Linux(os.getenv("UNIT", "nginx.service"))
    path = os.getenv("DB_PATH", "opspilot.sqlite")
    enabled = os.getenv("ENABLE_RESTART") == "1" and not os.getenv("HOST_SAMPLE")
    token = os.getenv("OPERATOR_TOKEN", "")

    def auth(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],
    ):
        if len(token) < 32:
            raise HTTPException(503, "Configure a strong operator token")
        if not secrets.compare_digest(credentials.credentials.encode(), token.encode()):
            raise HTTPException(403, "Invalid token")

    def db() -> sqlite3.Connection:
        conn = sqlite3.connect(path, timeout=3)
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS events(id TEXT,ts INTEGER,event TEXT);
        CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,unit TEXT,expires INTEGER);
        """)
        conn.executescript(history.SCHEMA + monitor.SCHEMA)
        return conn

    def record(conn: sqlite3.Connection, i: str, event: str) -> None:
        conn.execute("INSERT INTO events VALUES(?,?,?)", (i, int(time.time()), event))
        logging.getLogger("uvicorn.error").info(
            json.dumps({"incident": i, "event": event})
        )

    def audit(i: str, event: str) -> None:
        with closing(db()) as conn, conn:
            record(conn, i, event)

    @api.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard():
        return HTMLResponse(
            files("app").joinpath("dashboard.html").read_text(encoding="utf8"),
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'",
            },
        )

    @api.get("/snapshot", dependencies=[Depends(auth)])
    def snapshot():
        snapshot_id = uuid4().hex
        audit(snapshot_id, "snapshot")
        evidence = {}
        for name in TOOLS:
            try:
                evidence[name] = host.read(name)
            except (OSError, subprocess.SubprocessError, ValueError):
                evidence[name] = "unavailable"
        with closing(db()) as conn, conn:
            history.capture(conn, snapshot_id, evidence)
        return {
            "unit": host.unit,
            "evidence": evidence,
            "ai": bool(os.getenv("OPENAI_API_KEY")),
        }

    @api.get("/services", dependencies=[Depends(auth)])
    def services():
        audit(uuid4().hex, "read:services")
        return inventory()

    @api.get("/history", dependencies=[Depends(auth)])
    def timeline() -> dict:
        with closing(db()) as conn:
            result = history.recent(conn)
            if os.getenv("HOST_SAMPLE"):
                result["alerts"] = monitor.active(conn)
                result["notifications"] = [
                    {"timestamp": t, "event": e}
                    for t, e in conn.execute(
                        "SELECT ts,event FROM events WHERE event LIKE 'alertmanager:%' ORDER BY rowid DESC LIMIT 5"
                    )
                ]
            return result

    if os.getenv("HOST_SAMPLE"):

        @api.post("/internal/alerts", include_in_schema=False)
        def receive(body: dict):
            status = body.get("status")
            name = (
                (body.get("groupLabels") or {}).get("alertname")
                if isinstance(body.get("groupLabels"), dict)
                else None
            )
            if status not in ("firing", "resolved") or name not in (
                "UnitDown",
                "HighUsage",
                "CollectorDown",
                "ApiDown",
                "WebsiteDown",
            ):
                raise HTTPException(422, "Invalid notification")
            audit(uuid4().hex, f"alertmanager:{status}:{name}")
            return {"received": True}

        @api.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
        def metrics():
            return monitor.metrics(load_sample())

    @api.get("/health")
    def health():
        return {"status": "ok", "configured": len(token) >= 32}

    @api.post("/investigations", dependencies=[Depends(auth)])
    def start(body: Incident):
        selected = host
        if body.target is not None:
            if body.target not in SERVICES:
                raise HTTPException(422, "Unknown service selection")
            selected = Linux(SERVICES[body.target][1])
        i = uuid4().hex
        audit(i, "started")
        audit(i, "target:" + selected.unit)
        report = investigate(
            body.problem,
            selected,
            os.getenv("OPENAI_API_KEY", ""),
            os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            lambda event: audit(i, event),
        )
        proposal = None
        with closing(db()) as conn, conn:
            history.save(conn, i, selected.unit, report)
            record(conn, i, "completed:" + report["mode"])
            if (
                body.target is None
                and enabled
                and report["evidence"]["service"] == "failed"
            ):
                expires = int(time.time()) + 300
                conn.execute(
                    "INSERT INTO proposals VALUES(?,?,?)", (i, selected.unit, expires)
                )
                record(conn, i, "proposed_restart:" + selected.unit)
                proposal = {
                    "action": "restart",
                    "unit": selected.unit,
                    "expires": expires,
                }
        return {"id": i, "unit": selected.unit, "proposal": proposal, **report}

    @api.post("/investigations/{i}/decision", dependencies=[Depends(auth)])
    def decide(i: str, body: Decision):
        if not enabled:
            raise HTTPException(403, "Restart disabled")
        with closing(db()) as conn, conn:
            if (
                conn.execute(
                    "DELETE FROM proposals WHERE id=? AND unit=? AND expires>?",
                    (i, host.unit, int(time.time())),
                ).rowcount
                != 1
            ):
                raise HTTPException(409, "No valid proposal")
            record(conn, i, "approved" if body.approve else "rejected")
        if not body.approve:
            return {"status": "rejected"}
        try:
            if host.read("service") != "failed":
                status = "skipped"
            else:
                audit(i, "restart_requested:" + host.unit)
                host.restart()
                status = (
                    "verified" if host.read("service") == "active" else "unverified"
                )
        except (OSError, subprocess.SubprocessError, ValueError):
            status = "unverified"
        audit(i, status)
        return {"status": status}

    @api.get("/investigations/{i}/audit", dependencies=[Depends(auth)])
    def events(i: str):
        with closing(db()) as conn:
            return [
                {"timestamp": ts, "event": event}
                for ts, event in conn.execute(
                    "SELECT ts,event FROM events WHERE id=? ORDER BY rowid", (i,)
                )
            ]

    return api


app = create_app()
