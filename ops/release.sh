#!/bin/bash
set -euo pipefail
umask 077
docker compose config -q
docker compose build api
docker compose pull proxy prometheus alertmanager grafana loki
docker compose run --rm --no-deps --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml
docker compose run --rm --no-deps --entrypoint amtool alertmanager check-config /etc/alertmanager/config.yml
docker compose run --rm --no-deps proxy nginx -t
docker compose up -d --wait --wait-timeout 180
docker compose ps
curl -fsS --retry 8 --retry-connrefused --cacert runtime/tls/server.crt https://localhost:8443/health
curl -fsS --retry 8 --retry-connrefused http://127.0.0.1:3000/api/health
docker compose exec -T api python - <<'PY'
import time, urllib.request as u,json
for url in ("http://alertmanager:9093/-/ready","http://loki:3100/ready","http://prometheus:9090/api/v1/targets"):
    for attempt in range(30):
        try:
            with u.urlopen(url,timeout=4) as response:
                if url.endswith("targets"):
                    targets=json.load(response)["data"]["activeTargets"]
                    if not any(t["health"]=="up" and t["labels"]["job"]=="opspilot" for t in targets):
                        raise OSError("Missing OpsPilot scrape")
                print("Ready",url)
                break
        except OSError:
            if attempt==29:raise
            time.sleep(3)
PY
