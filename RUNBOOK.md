# OpsPilot AI lab release

The release is for a single RHEL 9 VM. It leaves the original native service, history and tunnel on port 8715 intact. The Compose dashboard has its own credentials and database. The new static page is based on the lab lesson. Your originals stay in /opt/opspilot-web.

## Prerequisites and trust

Use a lab VM approved for Docker and public GitHub access. Allow room for image layers and time-series data. Check free disk and memory before the first build, especially on a 4 GiB VM. The existing opspilot user needs GitHub SSH push access, an active user systemd session, /usr/local/bin/python3.11 and the original lab settings file pointing at a venv with psutil. The installer uses this path only. Docker Compose v2 or later runs under root. Jenkins needs Git, Pipeline, curl, Docker access, a built-in executor and read access to the public repository.

The Docker-enabled agent can control this VM. Only trusted maintainers should write main, change Jenkins jobs or run builds. Never build untrusted pull requests on this node. Use an isolated agent for production. Confirm your office permits public uploads. Do not publish work files, tokens, private keys, the VM settings or incident databases.

## Install

1. Keep the Windows CMD file and bundle together. Run the installer as your normal Windows user. It uses the known SSH host key and verifies the bundle checksum on the VM. Enter the VM password at SSH prompts and the Git key passphrase if requested. It pushes the bundle's main branch to the public repository without force. A divergent branch stops installation.
2. The independent release checkout is in ~/.local/share/opspilot-stack. The installer creates a private .env and 90-day self-signed localhost certificate. It enables the user collector. Enter the VM root password at the su prompt for local Docker operations. Existing services on 8443 or 3000 will cause a port conflict. No firewall change is needed.
3. For automated job creation enter the Jenkins username and an API token created under your Jenkins user profile, Security, API Token. The token is read without echo and held in memory. Revoke the setup token after use. A blank username skips Jenkins. If using the UI instead, create a Pipeline named opspilot-github-main, choose Pipeline script from SCM and Git. Enter https://github.com/rishir833/opspilot-ai.git with branch */main and script path Jenkinsfile. Save and run once to establish polling. Disable old jobs that also publish on port 8081 before scheduling conflicting builds.
4. First build runs isolated tests, builds the API and static image from the same commit, then tests and replaces the website. Jenkins polls main about every five minutes. Check the job console and refresh the website. The API image is built for manual promotion. The privileged monitoring stack and secrets stay outside the Jenkins workspace.

## Access

Keep your previous SSH tunnel for Jenkins and the website. In another PowerShell session, replace VM_HOST with your RHEL address and run

    ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8443:127.0.0.1:8443 -L 127.0.0.1:3000:127.0.0.1:3000 opspilot@VM_HOST

The companion tunnel launcher does this for the original lab address. Use https://localhost:8443 for the new incident dashboard and http://127.0.0.1:3000 for Grafana. Before trusting the local TLS certificate, compare its SHA-256 fingerprint with the one from the installer. For CLI verification inside RHEL run

    cd ~/.local/share/opspilot-stack
    curl --cacert runtime/tls/server.crt https://localhost:8443/health
    grep '^OPERATOR_TOKEN=' .env
    grep '^GRAFANA_PASSWORD=' .env

Use only the value after the equals sign. Keep the values private. Grafana username is admin. The preloaded dashboard is OpsPilot | RHEL operations. Other ports stay on the Compose network. Credentials are generated only on first installation. Grafana stores its own password after initialization. To enable manual AI investigations add OPENAI_API_KEY to the private .env in an editor, then recreate the API under root with docker compose up -d --no-deps api. The original native dashboard retains its own model settings. Automatic incidents do not call the model.

## Verify and troubleshoot

Run systemctl --user status opspilot-collector as opspilot. A sample older than 90 seconds is treated as unavailable. Journal counts depend on the existing user permissions. Check the Incidents tab after refreshing. Two failed monitor checks open one incident. A good sample records recovery in its audit. A missing collector leaves previous incidents open until measurements resume. The monitor checks the HTTP website independently of the host nginx service. Prometheus scrapes every 30 seconds. Alertmanager sends firing and resolved summaries internally. Loki stores structured alert counts and component names. The logs do not include raw journal lines. If the API itself is down, its inbox cannot receive alerts during that outage. Use Grafana to check the Prometheus target. There is no external pager.

Under root in the release directory run docker compose ps and docker compose logs --tail 40 api proxy prometheus alertmanager grafana loki. Redact sensitive content before sharing. Never paste docker compose config output containing secrets. Use docker compose config -q for validation.

## Failure drill and recovery

Run python -m pytest -q tests/test_monitor.py tests/test_delivery.py in a dev environment for the non-disruptive drill. It verifies deduplication, recovery events, unavailable telemetry and approval handling.

Only in an approved downtime window, with no build running, stop the test deployment using docker stop opspilot-nginx. Leave SSH, Jenkins and the native services running. Wait about three minutes and refresh Incidents. From the release directory as the Docker administrator run /usr/local/bin/python3.11 ops/recover.py. Review the displayed image and type RESTORE to start the exited lab container. The helper checks its state again and verifies the returned page. Refresh Incidents after the next sample and review the resolved event. If the helper cannot verify recovery, inspect docker logs --tail 40 opspilot-nginx and the job console.

## Rollback and backups

A failed website health check triggers restoration of the previous container. For manual rollback inspect docker ps -a and docker images, then run bash ops/deploy-web.sh opspilot-web:COMMIT with an existing known-good tag. The old container is stopped during cutover, so brief downtime is possible.

For a reviewed API promotion set RELEASE to the full built commit SHA in the private .env. Verify the local image exists and run docker compose up -d --no-build --no-deps --wait api. Verify /health and /services. Restore the previous RELEASE value and repeat if verification fails. The first local image tag is local. Review migrations and back up data before changing versions.

As root in the release folder use umask 077 and docker compose stop api followed by docker compose cp api:/data/opspilot.sqlite ./runtime/audit-backup.sqlite and docker compose start api. Store an encrypted copy separately. Restore only with the API stopped, copy the backup into the same container path with docker compose cp and ensure ownership is 10001 before restarting. Back up the private .env and TLS files separately. Monitor disk usage for logs, images and volumes.

To suspend the stack run docker compose down without -v. As opspilot run systemctl --user disable --now opspilot-collector. Disable the Jenkins job separately. The original dashboard remains independent.


## Acceptance checks

From the lab VM, run the reviewed ops/acceptance.py using /usr/local/bin/python3.11 with Docker access and permission to read the private stack settings. It checks local TLS, endpoint access, Grafana, metrics and Loki. It restores an online SQLite backup in temporary storage, starts a disposable copy of the current website on an ephemeral loopback port, stops and restarts that copy, then removes it. Incident transitions are replayed in a separate in-memory database. The native model call is skipped unless CHECK_LIVE_AI is explicitly set to yes. A live investigation can incur charges. Read the final failure count and individual checks.

For a repeatable offline exercise use python -m pytest -q tests/test_incident_flow.py. This tests simulated webhook messages, AI analysis, provider failure, recovery history and a database restore without contacting outside services.

## Live delivery verification

The Windows verification launcher uses a Git bundle containing the public documentation and tests. It fast-forwards the lab checkout only from the reviewed release and pushes without force. Jenkins may deploy the unchanged website again when main advances.

The check sends one manual investigation to the existing native dashboard on the VM. This may make multiple billable model requests within that investigation. Success requires an AI-mode answer, next check and completed AI audit event. The model cannot perform recovery. The containerized API keeps its independent environment.

The alert check injects a synthetic WebsiteDown directly into the private Alertmanager API. It uses a unique test service label and expires automatically. The OpsPilot inbox stores only alert name and status, so the test appears as WebsiteDown firing and resolved. Check the drill time before treating these two entries as a real outage. This check covers the receiver path. Prometheus rules and website health are verified separately. No live website is taken down.
