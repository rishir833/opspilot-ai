#!/bin/bash
set -euo pipefail
test "$(id -un)" = opspilot
bundle=${1:-$HOME/opspilot-release.bundle}
root=$HOME/.local/share/opspilot-stack
origin=git@github.com:rishir833/opspilot-ai.git
if [ ! -d "$root" ]; then
    mkdir -p "$HOME/.local/share"
    git clone -b main "$bundle" "$root"
    git -C "$root" remote set-url origin "$origin"
fi
cd "$root"
test "$(git remote get-url origin)" = "$origin"
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain)" || { echo "Release checkout has changes. Review first."; exit 1; }
git bundle verify "$bundle"
test "$(git rev-parse HEAD)" = "$(git bundle list-heads "$bundle" refs/heads/main | cut -d' ' -f1)" || { echo "Existing release differs. Review before changing it."; exit 1; }
chmod 700 "$root"
git push -u origin main
test "$(git ls-remote origin refs/heads/main | cut -f1)" = "$(git rev-parse HEAD)"
echo "GitHub main verified."
/usr/local/bin/python3.11 ops/bootstrap.py
/usr/local/bin/python3.11 ops/jenkins.py
