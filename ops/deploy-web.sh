#!/bin/bash
set -euo pipefail
image=${1:?Specify a tested image tag}
name=opspilot-nginx
previous=$name-previous
wait_for_site() {
    local page attempt
    for attempt in {1..12}; do
        if page=$(curl -fsS --connect-timeout 2 --max-time 4 http://127.0.0.1:8081/) &&
            grep -q OpsPilot <<< "$page"; then
            return 0
        fi
        sleep 1
    done
    echo "Website did not return the expected OpsPilot page" >&2
    return 1
}
docker image inspect "$image" >/dev/null
docker info >/dev/null
prior=false
if docker inspect --type container "$name" >/dev/null 2>&1; then
    case $(docker inspect -f '{{.Config.Image}}' "$name") in
        opspilot-web:*|nginx:alpine) ;;
        *) echo "Refusing to replace an unrelated container"; exit 1 ;;
    esac
    if docker inspect --type container "$previous" >/dev/null 2>&1; then
        test "$(docker inspect -f '{{.State.Running}}' "$previous")" = false
        test "$(docker inspect -f '{{.Config.Image}}' "$previous" | cut -d: -f1)" = opspilot-web || test "$(docker inspect -f '{{.Config.Image}}' "$previous")" = nginx:alpine
        docker rm "$previous"
    fi
    docker rename "$name" "$previous"
    prior=true
fi
candidate=""
rollback() {
    trap - EXIT
    if [ -n "$candidate" ]; then docker rm -f "$candidate" || true; fi
    if $prior; then
        docker rename "$previous" "$name"
        docker start "$name"
        wait_for_site
        echo "Previous website restored"
    fi
    exit 1
}
trap rollback EXIT
if $prior; then docker stop "$previous"; fi
candidate=$(docker run -d --restart unless-stopped --name "$name" -p 127.0.0.1:8081:80 "$image")
wait_for_site
trap - EXIT
echo "Healthy: $image"
