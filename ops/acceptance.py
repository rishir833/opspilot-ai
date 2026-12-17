"""Isolated acceptance checks. Run locally on the lab VM with Docker access."""

import base64
import hashlib
import json
import os
import re
import ssl
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

ROOT = Path("/home/opspilot/.local/share/opspilot-stack")
failed = []


def check(label, fn):
    try:
        if not fn():
            raise ValueError("check failed")
        print("PASS", label, flush=True)
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as e:
        failed.append(label)
        print("FAIL", label, type(e).__name__, getattr(e, "code", ""), flush=True)


def docker(*args):
    return subprocess.run(
        ["docker", *args], text=True, capture_output=True, timeout=60, check=True
    ).stdout.strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, auth=None, context=None, body=None):
    client = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        NoRedirect(),
        urllib.request.HTTPSHandler(context=context),
    )
    headers = {"Authorization": auth} if auth else {}
    if body:
        headers["Content-Type"] = "application/json"
    with client.open(
        urllib.request.Request(url, data=body, headers=headers),
        timeout=95 if body else 6,
    ) as response:
        return response.read()


def denied(url, codes, ctx):
    try:
        request(url, context=ctx)
    except HTTPError as exc:
        return exc.code in codes
    return False


def site(port):
    try:
        return b"OpsPilot" in request(f"http://127.0.0.1:{port}/")
    except OSError:
        return False


def up(cid):
    for _ in range(20):
        port = docker("port", cid, "80/tcp").split(":")[-1]
        if port.isdigit() and site(port):
            return int(port)
        time.sleep(0.5)
    raise RuntimeError("readiness")


def drill(api):
    image = docker("inspect", "-f", "{{.Image}}", "opspilot-nginx")
    if not re.fullmatch("sha256:[a-f0-9]{64}", image):
        return False
    cid = docker(
        "run",
        "--pull=never",
        "-d",
        "--label",
        "opspilot.drill=true",
        "-p",
        "127.0.0.1::80",
        image,
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        return False
    try:
        port = up(cid)
        docker("stop", "-t", "5", cid)
        if site(port) or not site(8081):
            return False
        docker("start", cid)
        up(cid)
        return docker("exec", api, "python", "-c", DRILL) == "verified" and site(8081)
    finally:
        docker("rm", "-f", cid)


DRILL = """
import sqlite3
from app import monitor,history
c=sqlite3.connect(':memory:')
c.executescript('CREATE TABLE events(id TEXT,ts INTEGER,event TEXT);'+history.SCHEMA+monitor.SCHEMA)
s={'host':{'cpu':1,'memory':2,'disk':3},'units':{},'website':False}
for t in (1,2,3):monitor.tick(c,s,t)
assert len(monitor.active(c))==len(history.recent(c)['incidents'])==1
assert monitor.active(c)[0]['name']=='website'
s['website']=True
monitor.tick(c,s,4)
assert not monitor.active(c)
assert c.execute("SELECT count(*) FROM events WHERE event='resolved:website'").fetchone()==(1,)
print("verified")
"""

BACKUP = """
import sqlite3,tempfile
with tempfile.TemporaryDirectory() as d:
    src=sqlite3.connect('file:/data/opspilot.sqlite?mode=ro',uri=True,timeout=5)
    saved=sqlite3.connect(d+'/backup.db')
    src.backup(saved)
    copy=sqlite3.connect(d+'/restore.db')
    saved.backup(copy)
    assert copy.execute('pragma integrity_check').fetchone()==('ok',)
    for table in ('samples','events','alerts','summaries'):
        q='SELECT count(*) FROM '+table
        assert saved.execute(q).fetchone()==copy.execute(q).fetchone()
    assert copy.execute('SELECT count(*) FROM samples').fetchone()[0]>0
    print('verified')
"""

OBSERVE = """
import json,urllib.request as u
def read(url):
    with u.urlopen(url,timeout=5) as r:return json.load(r)
p='http://prometheus:9090/api/v1/'
assert any(t['health']=='up' and t['labels']['job']=='opspilot' for t in read(p+'targets')['data']['activeTargets'])
rules=[r for g in read(p+'rules')['data']['groups'] for r in g['rules']]
assert {'UnitDown','HighUsage','ApiDown','WebsiteDown','CollectorDown'} <= {r['name'] for r in rules if r['health']=='ok'}
assert read(p+'alertmanagers')['data']['activeAlertmanagers']
assert read('http://alertmanager:9093/api/v2/status')['config']['original'].find('webhook_configs')>=0
print('verified')
"""


def main():
    os.chdir(ROOT)
    env = dict(
        line.split("=", 1)
        for line in Path(".env").read_text().splitlines()
        if "=" in line
    )
    cert = Path("runtime/tls/server.crt")
    ctx = ssl.create_default_context(cafile=str(cert))
    print(
        "TLS certificate SHA256",
        hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest(),
    )
    url = "https://localhost:8443"

    def api_get(path):
        return json.loads(request(url + path, "Bearer " + env["OPERATOR_TOKEN"], ctx))

    check("HTTPS API", lambda: api_get("/health")["configured"])
    check("Anonymous access denied", lambda: denied(url + "/history", (401, 403), ctx))
    check(
        "Internal routes private",
        lambda: all(
            denied(url + p, (404,), ctx) for p in ("/metrics", "/internal/alerts")
        ),
    )
    check(
        "Six services active",
        lambda: sum(i["status"] == "active" for i in api_get("/services")) == 6,
    )
    check(
        "Recent host telemetry",
        lambda: time.time() - api_get("/history")["samples"][-1]["ts"] < 100,
    )
    check("Website reachable", lambda: site(8081))

    def grafana(path):
        auth = (
            "Basic "
            + base64.b64encode(("admin:" + env["GRAFANA_PASSWORD"]).encode()).decode()
        )
        return json.loads(request("http://127.0.0.1:3000/api/" + path, auth))

    check(
        "Grafana dashboard",
        lambda: len(grafana("dashboards/uid/opspilot")["dashboard"]["panels"]) >= 5,
    )

    def prom(metric):
        result = grafana("datasources/proxy/uid/prom/api/v1/query?query=" + metric)[
            "data"
        ]["result"]
        return [float(r["value"][1]) for r in result]

    check("Grafana shows six units", lambda: prom("opspilot_unit_up") == [1] * 6)
    check("Grafana website metric", lambda: prom("opspilot_website_up") == [1])
    check(
        "Loki incident stream",
        lambda: (
            "opspilot"
            in grafana("datasources/proxy/uid/loki/loki/api/v1/label/job/values")[
                "data"
            ]
        ),
    )
    api = docker(
        "ps",
        "-q",
        "--filter",
        "label=com.docker.compose.project=opspilot",
        "--filter",
        "label=com.docker.compose.service=api",
    )
    if not re.fullmatch("[a-f0-9]{12,64}", api):
        raise SystemExit("API container unavailable")
    check(
        "Prometheus rules and Alertmanager connection",
        lambda: docker("exec", api, "python", "-c", OBSERVE) == "verified",
    )
    check(
        "SQLite backup and isolated restore",
        lambda: docker("exec", api, "python", "-c", BACKUP) == "verified",
    )
    check(
        "Disposable container recovery and isolated incident lifecycle",
        lambda: drill(api),
    )
    if os.getenv("CHECK_LIVE_AI") == "yes":

        def ai():
            settings = json.loads(
                Path("/home/opspilot/.local/share/opspilot/settings.json").read_text()
            )
            result = json.loads(
                request(
                    "http://127.0.0.1:18715/investigations",
                    "Bearer " + settings["token"],
                    body=b'{"problem":"service health check","target":"web"}',
                )
            )
            return result["mode"] == "ai" and bool(result["analysis"]["hypothesis"])

        check("Native manual AI investigation", ai)
    else:
        print("SKIP optional live AI")
    print("Finished. Failed checks:", len(failed))


if __name__ == "__main__":
    main()
