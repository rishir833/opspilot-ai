"""Operator-approved recovery for the local lab web container only."""

import subprocess
import urllib.request


def recover(run=subprocess.run, ask=input, fetch=urllib.request.urlopen):
    name = "opspilot-nginx"

    def state():
        return run(
            [
                "docker",
                "inspect",
                "--format",
                "{{.State.Status}} {{.Config.Image}}",
                name,
            ],
            check=True,
            timeout=8,
            capture_output=True,
            text=True,
        ).stdout.strip()

    old = state()
    if not old.startswith("exited opspilot-web:"):
        return "Skipped. Expected an exited OpsPilot website."
    if ask("Type RESTORE to start " + old + ": ") != "RESTORE" or state() != old:
        return "Cancelled or state changed."
    run(["docker", "start", name], check=True, timeout=30)
    import time

    for _ in range(10):
        try:
            with fetch("http://127.0.0.1:8081/", timeout=3) as response:
                if b"OpsPilot" in response.read(65536):
                    return "Verified website recovery."
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError("Website did not recover")


if __name__ == "__main__":
    print(recover())
