"""Create only a new lab pipeline via the loopback Jenkins API."""

import json
import time
import urllib.request as http
import xml.etree.ElementTree as ET
from base64 import b64encode
from getpass import getpass
from urllib.error import HTTPError

URL = "http://127.0.0.1:8080/"
JOB = "opspilot-github-main"
SCM = "https://github.com/rishir833/opspilot-ai.git"


def definition():
    project = ET.Element("flow-definition", plugin="workflow-job")
    ET.SubElement(
        project, "description"
    ).text = "Trusted main branch only. Private lab deployment."
    d = ET.SubElement(
        project,
        "definition",
        {"class": "org.jenkinsci.plugins.workflow.cps.CpsScmFlowDefinition"},
    )
    scm = ET.SubElement(d, "scm", {"class": "hudson.plugins.git.GitSCM"})
    remote = ET.SubElement(
        ET.SubElement(scm, "userRemoteConfigs"), "hudson.plugins.git.UserRemoteConfig"
    )
    ET.SubElement(remote, "url").text = SCM
    branch = ET.SubElement(
        ET.SubElement(scm, "branches"), "hudson.plugins.git.BranchSpec"
    )
    ET.SubElement(branch, "name").text = "*/main"
    ET.SubElement(d, "scriptPath").text = "Jenkinsfile"
    ET.SubElement(d, "lightweight").text = "false"
    return ET.tostring(project)


class LocalOnly(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def setup():
    user = input("Jenkins admin username (Enter to skip job setup): ").strip()
    if not user:
        return
    auth = b64encode(
        (user + ":" + getpass("Jenkins API token (hidden): ")).encode()
    ).decode()
    client = http.build_opener(http.ProxyHandler({}), LocalOnly())

    def call(path, data=None):
        req = http.Request(
            URL + path,
            data=data,
            headers={
                "Authorization": "Basic " + auth,
                "Content-Type": "application/xml",
            },
        )
        try:
            with client.open(req, timeout=25) as res:
                return res.read()
        except HTTPError as error:
            if data is not None and error.code in (302, 303):
                return b""
            raise

    try:
        call("job/" + JOB + "/api/json")
    except HTTPError as e:
        if e.code != 404:
            raise
    else:
        print("Existing job left untouched.")
        return
    call("createItem?name=" + JOB, definition())
    call("job/" + JOB + "/api/json")
    call("job/" + JOB + "/build", b"")
    print("Build requested. Waiting for Jenkins.", flush=True)
    for _ in range(200):
        build = json.loads(call("job/" + JOB + "/api/json")).get("lastBuild")
        if build:
            result = json.loads(
                call("job/" + JOB + "/" + str(build["number"]) + "/api/json")
            ).get("result")
            if result:
                print("Jenkins result:", result)
                if result != "SUCCESS":
                    raise SystemExit("Review Jenkins console output.")
                return
        time.sleep(5)
    raise SystemExit("Build not verified within the wait period. Check Jenkins.")


if __name__ == "__main__":
    setup()
