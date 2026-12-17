"""Run as opspilot on RHEL, never as root. No credentials enter the Git tree."""

import getpass
import json
import os
import secrets
import shlex
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
ROOT = HOME / ".local/share/opspilot-stack"
RUNTIME = ROOT / "runtime"
CONFIG = HOME / ".local/share/opspilot/settings.json"
UNIT = HOME / ".config/systemd/user/opspilot-collector.service"


def run(*args):
    subprocess.run(args, check=True)


def setup():
    if getpass.getuser() != "opspilot" or os.getuid() == 0:
        sys.exit("Run as opspilot.")
    os.chdir(ROOT)
    os.umask(0o077)
    settings = json.loads(CONFIG.read_text())
    python = Path(settings["lab"]) / ".venv/bin/python"
    run(python, "-c", "import psutil")
    tls = RUNTIME / "tls"
    tls.mkdir(parents=True, exist_ok=True)
    telemetry = RUNTIME / "telemetry"
    telemetry.mkdir(exist_ok=True)
    telemetry.chmod(0o755)
    env = ROOT / ".env"
    if not env.exists():
        with env.open("x") as f:
            f.write(
                "OPERATOR_TOKEN="
                + secrets.token_hex(32)
                + "\nGRAFANA_PASSWORD="
                + secrets.token_hex(24)
                + "\n"
            )
    if not (tls / "server.key").exists():
        run(
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:3072",
            "-nodes",
            "-days",
            "90",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout",
            tls / "server.key",
            "-out",
            tls / "server.crt",
        )
    run(
        "openssl",
        "x509",
        "-in",
        tls / "server.crt",
        "-noout",
        "-fingerprint",
        "-sha256",
        "-checkend",
        "0",
    )
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    unit = f"""[Unit]
Description=OpsPilot read-only host collector
[Service]
ExecStart={python} {ROOT}/app/linux.py
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes
UMask=0077
[Install]
WantedBy=default.target
"""
    if UNIT.exists() and UNIT.read_text() != unit:
        sys.exit("Existing collector unit differs. Review it before replacing.")
    UNIT.write_text(unit)
    run("systemctl", "--user", "daemon-reload")
    run("systemctl", "--user", "enable", "opspilot-collector")
    run("systemctl", "--user", "restart", "opspilot-collector")
    for _ in range(50):
        sample = telemetry / "sample.json"
        if sample.exists() and time.time() - sample.stat().st_mtime < 60:
            break
        time.sleep(1)
    else:
        sys.exit("Collector unavailable. Check journalctl --user -u opspilot-collector")
    print("Enter RHEL root password at the su prompt for Docker Compose.", flush=True)
    command = "cd " + shlex.quote(str(ROOT)) + " && bash ops/release.sh"
    run("su", "-", "root", "-c", command)
    context = ssl.create_default_context(cafile=str(tls / "server.crt"))
    token = next(
        x.split("=", 1)[1]
        for x in env.read_text().splitlines()
        if x.startswith("OPERATOR_TOKEN=")
    )
    for path in ("health", "services", "history"):
        req = urllib.request.Request(
            "https://localhost:8443/" + path,
            headers={"Authorization": "Bearer " + token},
        )
        with urllib.request.urlopen(req, context=context, timeout=10) as res:
            result = json.load(res)
            if path == "services" and (
                len(result) != 6 or all(x["status"] == "unavailable" for x in result)
            ):
                sys.exit("Host checks unavailable")
            print("Verified", path)
    print(
        "New credentials remain in ~/.local/share/opspilot-stack/.env. Existing dashboard unchanged."
    )


if __name__ == "__main__":
    setup()
