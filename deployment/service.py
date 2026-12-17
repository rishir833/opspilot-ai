"""Install the bundled dashboard under the existing unprivileged lab account."""

import base64
import getpass
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
import warnings
from pathlib import Path

HOME = Path.home()
ROOT = HOME / ".local/share/opspilot"
UNIT = HOME / ".config/systemd/user/opspilot.service"
AUTH = HOME / ".ssh/authorized_keys"
CONFIG = ROOT / "settings.json"
ARCHIVE = ROOT / "dashboard.pyz"
PORT = 18715


def write(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + "." + secrets.token_hex(6))
    with temp.open("xb") as stream:
        stream.write(data)
    temp.chmod(0o600)
    temp.replace(path)


def service(*args: str) -> None:
    subprocess.run(["systemctl", "--user", "--no-pager", *args], check=True, timeout=45)


def lab() -> Path:
    if CONFIG.exists():
        return Path(json.loads(CONFIG.read_text())["lab"])
    folders = sorted(
        (HOME / "opspilot-ai").glob("lab-*"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for filename in ("dashboard.sqlite", "audit.sqlite"):
        for folder in folders:
            if (folder / filename).is_file() and (
                folder / ".venv/bin/python"
            ).is_file():
                return folder
    sys.exit("No existing OpsPilot lab found. Run the lab setup first.")


def serve() -> None:
    settings = json.loads(CONFIG.read_text())
    for name in list(os.environ):
        if name.startswith(("OPENAI_", "LANGCHAIN_", "LANGSMITH_")):
            del os.environ[name]
    os.environ.update(
        OPERATOR_TOKEN=settings["token"],
        OPENAI_API_KEY=settings["key"],
        OPENAI_MODEL="gpt-4.1-mini",
        DB_PATH=str(Path(settings["lab"]) / "dashboard.sqlite"),
        UNIT="sshd.service",
        ENABLE_RESTART="0",
    )
    import uvicorn

    from app.main import app

    uvicorn.run(app, host="127.0.0.1", port=PORT)


def key_line(encoded: str) -> bytes:
    raw = base64.b64decode(encoded, validate=True).decode("ascii").strip().split()
    if (
        len(raw) != 3
        or raw[0] != "ssh-ed25519"
        or raw[2] != "opspilot-tunnel"
        or not re.fullmatch("[A-Za-z0-9+/=]+", raw[1])
    ):
        raise ValueError("Invalid dedicated public key")
    return (
        f'restrict,port-forwarding,permitopen="127.0.0.1:{PORT}",command="/usr/bin/false" '
        + " ".join(raw)
    ).encode()


def authorize(line: bytes) -> None:
    AUTH.parent.mkdir(mode=0o700, exist_ok=True)
    if AUTH.is_symlink() or AUTH.parent.is_symlink():
        sys.exit("Refusing to modify a linked SSH path.")
    existing = AUTH.read_bytes() if AUTH.exists() else b""
    if line not in existing.splitlines():
        with AUTH.open("ab") as stream:
            stream.write(
                (b"\n" if existing and not existing.endswith(b"\n") else b"")
                + line
                + b"\n"
            )


def unit_text(folder: Path) -> str:
    return f"""# Managed by OpsPilot
[Unit]
Description=OpsPilot Linux dashboard
After=network.target

[Service]
WorkingDirectory={ROOT}
ExecStart={folder}/.venv/bin/python {ARCHIVE} serve
Restart=on-failure
RestartSec=8
UMask=0077
NoNewPrivileges=yes

[Install]
WantedBy=default.target
"""


def verify(token: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/history", headers={"Authorization": "Bearer " + token}
    )
    for _ in range(30):
        try:
            with opener.open(request, timeout=3) as response:
                if "samples" in json.load(response):
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError(
        "History check failed. Inspect systemctl --user status opspilot.service"
    )


def update() -> None:
    if (
        not CONFIG.is_file()
        or not ARCHIVE.is_file()
        or not UNIT.read_text().startswith("# Managed by OpsPilot")
    ):
        sys.exit("Permanent installation required.")
    source = Path(sys.argv[0])
    token = json.loads(CONFIG.read_text())["token"]
    subprocess.run(
        [str(lab() / ".venv/bin/python"), str(source), "check"], check=True, timeout=45
    )
    previous = ARCHIVE.read_bytes()
    write(ARCHIVE, source.read_bytes())
    try:
        service("restart", UNIT.name)
        verify(token)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{PORT}/", timeout=5) as response:
            if b"Ask OpsPilot" not in response.read():
                raise RuntimeError("New dashboard missing")
    except (subprocess.SubprocessError, RuntimeError, OSError, ValueError):
        write(ARCHIVE, previous)
        service("restart", UNIT.name)
        raise
    print("Dashboard updated and history verified. Refresh http://127.0.0.1:8715/")


def install(encoded: str) -> None:
    line = key_line(encoded)
    folder = lab()
    if (
        not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(folder))
        or not (folder / ".venv/bin/python").exists()
    ):
        sys.exit("Check the existing lab directory.")
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    ROOT.chmod(0o700)
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    if UNIT.exists() and not UNIT.read_text().startswith("# Managed by OpsPilot"):
        sys.exit("Existing unrelated service found. No unit replaced.")
    service("show", "--property=Version")
    if not CONFIG.exists():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass(
            "Optional OpenAI key (hidden, stored in private settings.json on RHEL, Enter for offline): "
        ).strip()
        if key and (
            not key.startswith("sk-")
            or not key.isascii()
            or any(c.isspace() for c in key)
        ):
            sys.exit("Invalid key format.")
        write(
            CONFIG,
            json.dumps(
                {"lab": str(folder), "token": secrets.token_hex(32), "key": key}
            ).encode(),
        )
    token = json.loads(CONFIG.read_text())["token"]
    source = Path(sys.argv[0])
    subprocess.run(
        [str(folder / ".venv/bin/python"), str(source), "check"], check=True, timeout=45
    )
    previous = {p: p.read_bytes() if p.exists() else None for p in (ARCHIVE, UNIT)}
    write(ARCHIVE, source.read_bytes())
    write(UNIT, unit_text(folder).encode())
    try:
        service("daemon-reload")
        service("enable", UNIT.name)
        service("restart", UNIT.name)
        verify(token)
    except (subprocess.SubprocessError, RuntimeError):
        if previous[UNIT] is None:
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", UNIT.name], check=False
            )
        for p, data in previous.items():
            if data is None:
                p.unlink(missing_ok=True)
            else:
                write(p, data)
        service("daemon-reload")
        if previous[UNIT] is not None:
            service("restart", UNIT.name)
        raise
    authorize(line)
    if not Path("/var/lib/systemd/linger/opspilot").exists():
        subprocess.run(["loginctl", "enable-linger", "opspilot"], check=False)
    print("RHEL service and history verified.")
    print("Private dashboard token (save in a password manager, do not share):", token)
    if (
        subprocess.run(
            ["loginctl", "show-user", "opspilot", "-p", "Linger"],
            check=False,
            capture_output=True,
            text=True,
        ).stdout.strip()
        != "Linger=yes"
    ):
        print(
            "Boot startup pending. Run loginctl enable-linger opspilot as root in the VM."
        )
    else:
        print("Boot startup enabled.")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["check"]:
        from importlib.resources import files

        import uvicorn

        from app.main import app

        assert app.title and uvicorn.Config

        assert "Resource trends" in files("app").joinpath("dashboard.html").read_text(
            encoding="utf8"
        )
    elif (
        sys.argv[1:] == ["update"]
        and getpass.getuser() == "opspilot"
        and os.getuid() != 0
    ):
        update()
    elif sys.argv[1:] == ["serve"]:
        serve()
    elif (
        getpass.getuser() == "opspilot"
        and os.getuid() != 0
        and len(sys.argv) == 3
        and sys.argv[1] == "install"
    ):
        install(sys.argv[2])
    else:
        sys.exit("Run setup as opspilot.")
