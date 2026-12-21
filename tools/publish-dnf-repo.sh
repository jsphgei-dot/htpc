#!/bin/bash
# Puts the dnf repository metadata in DIR on the packages branch as rpm/CHANNEL, keeping the other channel's
# Usage: tools/publish-dnf-repo.sh CHANNEL DIR from a checkout that can push to origin
set -euo pipefail

channel=$1
meta=$(realpath "$2")
tree=$(mktemp -d)/packages
for attempt in 1 2 3; do
    git worktree remove --force "$tree" 2>/dev/null || true
    if git fetch -q origin +refs/heads/packages:refs/remotes/origin/packages 2>/dev/null; then
        git worktree add -q --detach "$tree" origin/packages
    else
        git worktree add -q --detach "$tree"
        git -C "$tree" switch -q --orphan packages
    fi
    rm -rf "$tree/rpm/$channel"
    mkdir -p "$tree/rpm"
    cp -r "$meta" "$tree/rpm/$channel"
    git -C "$tree" add -A
    git -C "$tree" -c user.name="htpc release" -c user.email="htpc-release@users.noreply.github.com" commit -qm "chore: publish the $channel dnf repository"
    if git -C "$tree" push -q origin HEAD:refs/heads/packages; then
        echo "published the $channel dnf repository"
        exit 0
    fi
    sleep $((attempt * 10))
done
echo "couldn't push the $channel dnf repository" >&2
exit 1
