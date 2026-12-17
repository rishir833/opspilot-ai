import http.client
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import psutil

TOOLS = ("cpu", "memory", "disk", "processes", "service", "logs")


SERVICES = {
    "ssh": ("SSH", "sshd.service"),
    "firewall": ("Firewalld", "firewalld.service"),
    "network": ("NetworkManager", "NetworkManager.service"),
    "docker": ("Docker", "docker.service"),
    "web": ("Nginx", "nginx.service"),
    "ci": ("Jenkins", "jenkins.service"),
}


class Linux:
    def __init__(self, unit: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,100}\.service", unit):
            raise ValueError("Expected one simple service unit")
        self.unit = unit

    def run(self, *args: str) -> str:
        return subprocess.run(
            args,
            check=True,
            capture_output=True,
            timeout=5,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        ).stdout.strip()

    def read(self, name: str) -> float | list[dict] | str | dict:
        if os.getenv("HOST_SAMPLE"):
            sample = load_sample()
            if not sample or name not in TOOLS:
                raise ValueError("No current measurement")
            if name in ("service", "logs"):
                code = next(
                    (c for c, (_, unit) in SERVICES.items() if unit == self.unit), None
                )
                if not code:
                    raise ValueError("Unknown unit")
                return sample["units"][code][name]
            return sample["host"][name]
        if name == "cpu":
            return psutil.cpu_percent(interval=0.25)
        if name == "memory":
            return psutil.virtual_memory().percent
        if name == "disk":
            usage = shutil.disk_usage("/")
            return round(100 * usage.used / usage.total, 1)
        if name == "processes":
            rows = []
            for p in psutil.process_iter(["pid", "name", "memory_percent"]):
                rows.append(
                    {
                        "pid": p.pid,
                        "name": p.info["name"],
                        "memory_pct": round(p.info["memory_percent"] or 0, 2),
                    }
                )
            return sorted(rows, key=lambda x: -x["memory_pct"])[:5]
        if name == "service":
            try:
                result = self.run(
                    "/usr/bin/systemctl",
                    "--no-pager",
                    "show",
                    "--property=LoadState,ActiveState",
                    self.unit,
                )
            except subprocess.CalledProcessError as exc:
                result = exc.stdout or ""
                if "LoadState=not-found" not in result:
                    return "unavailable"
            fields = dict(
                line.split("=", 1) for line in result.splitlines() if "=" in line
            )
            load = fields.get("LoadState")
            status = fields.get("ActiveState")
            if load in {"not-found", "masked"}:
                return load
            if load != "loaded":
                return "unavailable"
            return (
                status
                if status
                in {
                    "active",
                    "inactive",
                    "failed",
                    "activating",
                    "deactivating",
                    "reloading",
                    "maintenance",
                }
                else "unknown"
            )
        if name == "logs":
            try:
                raw = self.run(
                    "/usr/bin/journalctl",
                    "--no-pager",
                    "--system",
                    "-u",
                    self.unit,
                    "--since=15 minutes ago",
                    "-n",
                    "50",
                    "-p",
                    "warning",
                    "-o",
                    "cat",
                )
            except (
                PermissionError,
                FileNotFoundError,
                subprocess.TimeoutExpired,
                subprocess.CalledProcessError,
            ) as exc:
                return {"status": journal_error(exc)}
            return {
                k: sum(k in line.lower() for line in raw.splitlines())
                for k in ("timeout", "error", "denied", "out of memory")
            }
        raise ValueError("Invalid tool")

    def restart(self) -> None:
        if os.getenv("HOST_SAMPLE"):
            raise ValueError("Collector is read only")
        self.run("/usr/bin/systemctl", "--no-ask-password", "restart", self.unit)


def journal_error(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "journalctl_missing"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout"
    message = str(getattr(exc, "stderr", "")).lower()
    if (
        isinstance(exc, PermissionError)
        or "permission" in message
        or "access denied" in message
    ):
        return "access_denied"
    if "no journal files" in message:
        return "no_journal_files"
    return "journal_query_failed"


def inventory() -> list[dict]:
    result = []
    for code, (name, unit) in SERVICES.items():
        try:
            status = Linux(unit).read("service")
        except (OSError, subprocess.SubprocessError, ValueError):
            status = "unavailable"
        result.append({"code": code, "name": name, "unit": unit, "status": status})
    return result


def load_sample():
    try:
        data = json.loads(Path(os.environ["HOST_SAMPLE"]).read_text())
        if not 0 <= time.time() - data["ts"] < 90 or set(data["units"]) != set(
            SERVICES
        ):
            return None
        for key in ("cpu", "memory", "disk"):
            if not 0 <= data["host"][key] <= 100:
                return None
        if not all(
            isinstance(row.get("service"), str) for row in data["units"].values()
        ):
            return None
        return data
    except (AttributeError, OSError, ValueError, TypeError, KeyError):
        return None


def website_up():
    conn = http.client.HTTPConnection("127.0.0.1", 8081, timeout=3)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        return resp.status == 200 and b"OpsPilot" in resp.read(65536)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def collect():
    os.environ.pop("HOST_SAMPLE", None)
    directory = Path.home() / ".local/share/opspilot-stack/runtime/telemetry"
    directory.mkdir(parents=True, exist_ok=True)
    while True:
        base = Linux("nginx.service")
        host = {k: base.read(k) for k in ("cpu", "memory", "disk", "processes")}
        units = {}
        for code, (_, unit) in SERVICES.items():
            reader = Linux(unit)
            units[code] = {}
            for k in ("service", "logs"):
                try:
                    units[code][k] = reader.read(k)
                except (OSError, ValueError, subprocess.SubprocessError):
                    units[code][k] = "unavailable"
        tmp = directory / "sample.tmp"
        tmp.write_text(
            json.dumps(
                {
                    "ts": time.time(),
                    "host": host,
                    "units": units,
                    "website": website_up(),
                }
            )
        )
        tmp.chmod(0o644)
        tmp.replace(directory / "sample.json")
        time.sleep(30)


if __name__ == "__main__":
    collect()
