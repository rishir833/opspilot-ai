"""OpsPilot RHEL 9 lab installer. Run as root inside the guest."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

KEYS = {
    "docker": (
        "https://download.docker.com/linux/rhel/gpg",
        "e6c650e0700b1bf4868b693b30761b926844befc8a0acb7ac0dd9b1faf1b7423",
    ),
    "jenkins": (
        "https://pkg.jenkins.io/rpm-stable/repodata/repomd.xml.key",
        "d3b7e4096fed593eebdba3a2554c8cb9aafebe736910584e69e924b143e7b3d4",
    ),
    "java": (
        "https://packages.adoptium.net/artifactory/api/gpg/key/public",
        "a46d5d3ab75c3c86dddf1bfd2957a067a24b1c6b2d2ed2bc69294bf970c5160b",
    ),
    "nginx": (
        "https://nginx.org/keys/nginx_signing.key",
        "55385da31d198fa6a5012d40ae98ecb272a6c4e8fffffba94719ffd3e87de37a",
    ),
}
REPOS = {
    "docker": (
        "https://download.docker.com/linux/rhel/9/x86_64/stable",
        "docker-*,containerd.io",
    ),
    "jenkins": ("https://pkg.jenkins.io/rpm-stable", "jenkins"),
    "java": (
        "https://packages.adoptium.net/artifactory/rpm/rhel/9/x86_64",
        "temurin-21-*",
    ),
    "nginx": ("https://nginx.org/packages/rhel/9/x86_64/", "nginx*"),
}


def run(*args, quiet=False, timeout=180):
    return (
        subprocess.run(
            args,
            check=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            text=True,
            stdout=subprocess.PIPE if quiet else None,
            stderr=subprocess.PIPE if quiet else None,
        ).stdout
        or ""
    )


def installed(package):
    return (
        subprocess.run(["rpm", "-q", "--quiet", package], check=False).returncode == 0
    )


def repo(name):
    url, digest = KEYS[name]
    base, packages = REPOS[name]
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "signing.asc"
        run(
            "curl",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "-fsSL",
            "--retry",
            "2",
            "--max-time",
            "45",
            url,
            "-o",
            str(key),
        )
        if hashlib.sha256(key.read_bytes()).hexdigest() != digest:
            raise RuntimeError(
                "Signing key changed. Verify the vendor key before continuing."
            )
        dest = Path("/etc/pki/rpm-gpg") / ("RPM-GPG-KEY-opspilot-" + name)
        if dest.exists() and dest.read_bytes() != key.read_bytes():
            raise RuntimeError("Existing signing key differs")
        if not dest.exists():
            with dest.open("xb") as f:
                f.write(key.read_bytes())
    path = Path("/etc/yum.repos.d") / ("opspilot-" + name + ".repo")
    content = f"""[opspilot-{name}]
name=OpsPilot {name} stable
baseurl={base}
enabled=0
gpgcheck=1
gpgkey=file://{dest}
includepkgs={packages}
module_hotfixes=1
"""
    if name == "jenkins":
        content += "repo_gpgcheck=1\n"
    if path.exists() and path.read_text() != content:
        raise RuntimeError("Existing repository configuration differs")
    if not path.exists():
        with path.open("x") as f:
            f.write(content)
    return "--enablerepo=opspilot-" + name


def install(*packages, sources=()):
    opts = [repo(s) for s in sources]
    run(
        "dnf",
        "-y",
        "--setopt=install_weak_deps=False",
        "--setopt=protected_packages=dnf,systemd,openssh-server,NetworkManager,firewalld,podman,runc",
        *opts,
        "install",
        *packages,
        timeout=1200,
    )


def check_port(port):
    if run("ss", "-H", "-ltn", "sport", "=", str(port), quiet=True).strip():
        raise RuntimeError(f"Port {port} is already in use. No listener was stopped.")


def java():
    for package in ["java-21-openjdk-headless", "temurin-21-jre", "temurin-21-jdk"]:
        if installed(package):
            break
    else:
        package = "temurin-21-jre"
        install(package, sources=("java",))
    for binary in run("rpm", "-ql", package, quiet=True).splitlines():
        if (
            binary.startswith("/usr/lib/jvm/")
            and binary.endswith("/bin/java")
            and os.access(binary, os.X_OK)
        ):
            return binary
    raise RuntimeError("Java 21 binary could not be located")


def setup(name):
    if name == "nginx" and not installed("nginx"):
        check_port(80)
        install("nginx", sources=("nginx",))
    if name == "docker" and not installed("docker-ce"):
        if any(installed(p) for p in ("podman-docker", "docker-engine", "moby-engine")):
            raise RuntimeError(
                "Conflicting Docker-compatible package found. Nothing removed."
            )
        install(
            "docker-ce",
            "docker-ce-cli",
            "containerd.io",
            "docker-buildx-plugin",
            "docker-compose-plugin",
            sources=("docker",),
        )
    if name == "jenkins" and not installed("jenkins"):
        check_port(8080)
        binary = java()
        drop = Path("/etc/systemd/system/jenkins.service.d/60-opspilot.conf")
        content = f"""[Service]
Environment="JENKINS_LISTEN_ADDRESS=127.0.0.1"
Environment="JENKINS_PORT=8080"
Environment="JENKINS_JAVA_CMD={binary}"
Environment="JAVA_OPTS=-Djava.awt.headless=true -Xms128m -Xmx512m"
"""
        drop.parent.mkdir(parents=True, exist_ok=True)
        if drop.exists() and drop.read_text() != content:
            raise RuntimeError("Jenkins drop-in already exists with different settings")
        if not drop.exists():
            with drop.open("x") as f:
                f.write(content)
        install("fontconfig", "jenkins", sources=("jenkins",))
    run("systemctl", "daemon-reload")
    if name == "nginx":
        run("nginx", "-t")
    run("systemctl", "enable", "--now", name + ".service", timeout=300)
    run("systemctl", "is-active", "--quiet", name + ".service")
    if name == "docker":
        run(
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "version",
            "--format",
            "Engine {{.Server.Version}}",
        )
        run("docker", "compose", "version")
    else:
        url = "http://127.0.0.1/" if name == "nginx" else "http://127.0.0.1:8080/login"
        for _ in range(30):
            try:
                code = run(
                    "curl",
                    "--noproxy",
                    "*",
                    "--max-time",
                    "4",
                    "-so",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    url,
                    quiet=True,
                )
                if code in {"200", "301", "302", "303", "401", "403"}:
                    return "active, HTTP " + code
            except subprocess.CalledProcessError:
                pass
            time.sleep(2)
        raise RuntimeError("Service started but local HTTP readiness was not confirmed")
    return "active, Docker API verified"


def main():
    os.umask(0o022)
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin"
    release = platform.freedesktop_os_release()
    if (
        os.getuid() != 0
        or release["ID"] != "rhel"
        or release["VERSION_ID"].split(".")[0] != "9"
        or platform.machine() != "x86_64"
    ):
        sys.exit("Requires root on an x86_64 RHEL 9 VM.")
    if shutil.disk_usage("/").free < 3 * 1024**3:
        sys.exit("Less than 3 GiB available on root. Free space first.")
    run("df", "-h", "/")
    run("free", "-h")
    run("dnf", "repolist")
    results = {}
    for name in ("nginx", "jenkins", "docker"):
        print("\nInstalling and checking", name, flush=True)
        try:
            results[name] = setup(name)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            results[name] = "CHECK REQUIRED - " + str(exc)
            print(results[name], flush=True)
    print("\nOpsPilot installation results")
    for name, result in results.items():
        print(name, result)
    return int(any(s.startswith("CHECK") for s in results.values()))


if __name__ == "__main__":
    sys.exit(main())
