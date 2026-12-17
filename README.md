# OpsPilot AI

[Lab handover](HANDOVER.html) · [18-phase roadmap](ROADMAP.md) · [Runbook](RUNBOOK.md) · [Architecture](STACK.md)

Investigate one Linux lab host through a FastAPI service. A LangGraph workflow measures CPU, memory, root filesystem use and the configured systemd unit. It can inspect the top five processes by memory and count error keywords in up to 50 recent warning-or-higher journal entries from that unit.

## Start on a Linux VM

Use a non-root account with Python 3.11+ and a private writable checkout. Run these commands from the repository root in Bash.

```bash
umask 077
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export OPERATOR_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export UNIT=nginx.service
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 &
server_pid=$!
```

Choose an installed unit before startup. Wait for the startup message. Keep the same terminal for these requests. Stop the server with `kill "$server_pid"` when finished. Native startup reads environment variables directly.

```bash
curl -sS http://127.0.0.1:8000/health
base=http://127.0.0.1:8000/investigations
auth="Authorization: Bearer $OPERATOR_TOKEN"
curl -sS "$base" -H "$auth" -H 'Content-Type: application/json' \
  -d '{"problem":"Service down after a CPU spike"}' | python -m json.tool
```

Inspect the incident id, evidence, analysis, mode and proposal. Offline analysis flags resource readings at or above 90% and failed units. A single sample cannot establish causality. Missing permissions or binaries can produce unavailable results. Zero log matches may reflect limited journal access. Interactive API documentation is at http://127.0.0.1:8000/docs.

## Decisions and audit

Restart is disabled by default. In a disposable lab only, an administrator may grant narrowly scoped restart rights for the chosen service and set ENABLE_RESTART=1 before startup. Avoid running as root. Review the exact unit and impact first. A failed service can receive a one-time proposal valid for 300 seconds. The example rejects it. Change false to true only for an intended restart.

```bash
id=REPLACE_WITH_INCIDENT_ID
curl -sS "$base/$id/decision" -H "$auth" -H 'Content-Type: application/json' -d '{"approve":false}'
curl -sS "$base/$id/audit" -H "$auth"
```

The server consumes the proposal before acting. A recovered unit is skipped. Verified means systemd reported active immediately afterward. Check application health separately. A timeout can leave a restart in progress. Inspect the VM before retrying. Separate investigations can generate independent proposals. Use one operator and one worker.

DB_PATH defaults to opspilot.sqlite. Store it privately and manage retention manually. Audit events record tool names, mode and decisions. Full reports are returned to the caller only. The shared bearer token cannot distinguish operators or enforce separation of duties. Keep the API on loopback.

## Optional AI

Set OPENAI_API_KEY securely before startup to enable billable requests. OPENAI_MODEL defaults to gpt-4.1-mini and must support function calls and structured outputs. Only fixed symptom tags and selected measurements leave the host via the model client. Raw prompts, journal lines, process names, PIDs and unit names are excluded. Disable external tracing. The model can request missing diagnostics, never remediation. Analysis is advisory. API failures fall back to offline checks.

Each subprocess has a five-second timeout. Model requests use a 15-second client timeout with retries disabled. At most three AI collection rounds plus a possible offline fallback run per incident. No global request deadline is enforced.

## Container deployment

See the [release runbook](RUNBOOK.md) and [architecture diagram](STACK.md). Docker Compose runs FastAPI as a non-root user behind a private TLS reverse proxy. A user-level collector shares only sampled data. Host control and automated model calls are off. Grafana, Loki, Prometheus and Alertmanager operate on the private lab network.

## Development

Run `python -m pytest -q`, `ruff check app tests` and `ruff format --check app tests`. Tests use simulated infrastructure and model responses. CI repeats these checks on Ubuntu. Dependencies use version ranges. Validate new versions in a disposable environment before use. See ARCHITECTURE.md, ROADMAP.md and TASKS.md for scope and outstanding validation.
Process memory_pct is the share of system RAM. Per-process CPU is not collected. A zero CPU sample can reflect an idle interval.

## Dashboard
Visit / on the API origin. Connect with the private operator token. Refresh uses authenticated GET /snapshot for local measurements only. Investigate calls POST /investigations and retrieves its audit trail. Each AI investigation may incur costs. The snapshot and investigation are separate samples. The dashboard contains no restart controls.

Journal diagnostics query only the configured system unit. A status replaces counts when the command fails. Missing journal files or limited visibility can still leave gaps. No privileges are added.
Journal read errors are displayed locally. The AI receives only an unavailable marker for failed reads. This provides no evidence about SSH login attempts.

## Incident history and trends
GET /history requires the operator token. The latest 100 completed incidents are searchable in the browser. Older audit-only entries have no analysis. New summaries store tags, service status, resource readings, AI or offline findings and suggested checks in SQLite. Treat this database as private. Summaries and audit events persist until manually removed. The history excludes raw incident prompts, raw journal lines, process lists and credentials.

The chart displays the latest 60 of up to 1,440 samples. Points are equally spaced in collection order and timestamped at storage time. Missing readings leave gaps. Connecting, refreshing and completing an investigation each add a sample. There is no background polling or automatic AI billing.
For the isolated Compose deployment follow [the runbook](RUNBOOK.md).
The illustrated dashboard includes Overview, Investigate and Incidents. Explore a sample dashboard uses synthetic in-memory data only. The trend selector displays the latest 12, 30 or 60 readings. To upgrade a permanent installation, run Update-Dashboard.cmd alongside OpsPilot-Service.pyz and refresh port 8715.
The dashboard fills the viewport with narrow gutters. The compact widescreen layout keeps the primary metrics, chart and investigation controls visible on a 1366 by 768 display. Longer reports scroll vertically.

## Services

Open Services to check the six systemd units configured in app/linux.py. Refresh services reads only systemd status. Inspect selects a target and prepares a prompt. Investigate runs the diagnostic workflow and can incur API charges. The overview service card and journal remain pinned to the configured default.

GET /services requires a bearer token. POST /investigations accepts an optional target code from ssh, firewall, network, docker, web or ci. These map to fixed local unit names. Explicit targets are read-only even if default-unit restarts have been enabled separately. Unit missing means systemd could not find that particular name. The Docker check covers docker.service only. Container health and alternate installations require separate checks.
The optional RHEL 9 x86_64 lab installer in deployment/lab_services.py requires root. It checks signed RPMs from vendor repositories, enables Nginx, Jenkins LTS on localhost and Docker Engine, and verifies the services. It does not complete Jenkins onboarding. Repositories are disabled by default after installation. Enable the corresponding opspilot-* repositories explicitly for updates. Existing RHEL repositories must provide OS dependencies.
