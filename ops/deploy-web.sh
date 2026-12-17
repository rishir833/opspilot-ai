#!/bin/bash
set -euo pipefail
image=${1:?Specify a tested image tag}
name=opspilot-nginx
previous=$name-previous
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
        curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:8081/ >/dev/null
        echo "Previous website restored"
    fi
    exit 1
}
trap rollback EXIT
if $prior; then docker stop "$previous"; fi
candidate=$(docker run -d --restart unless-stopped --name "$name" -p 127.0.0.1:8081:80 "$image")
page=$(curl -fsS --retry 5 --retry-connrefused --max-time 4 http://127.0.0.1:8081/)
grep -q OpsPilot <<< "$page"
trap - EXIT
echo "Healthy: $image"
