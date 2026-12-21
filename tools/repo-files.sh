#!/bin/bash
# Writes the apt and dnf repository files and keys for CHANNEL into OUT, the same files the packages install
# Usage: tools/repo-files.sh CHANNEL OUT with gpg installed
set -euo pipefail

channel=$1
out=$2
here=$(cd "$(dirname "$0")/.." && pwd)
case "$channel" in
    nightly) apt_uri=https://github.com/jsphgei-dot/htpc-suite/releases/download/nightly-build/ ;;
    stable) apt_uri=https://github.com/jsphgei-dot/htpc-suite/releases/latest/download/ ;;
    *) echo "unknown channel $channel" >&2; exit 1 ;;
esac
mkdir -p "$out"
cp "$here/linux/htpc-suite-packages.asc" "$out/htpc-suite.asc"
gpg --dearmor < "$out/htpc-suite.asc" > "$out/htpc-suite.gpg"
cat > "$out/htpc-suite.sources" <<EOF
Types: deb
URIs: $apt_uri
Suites: ./
Signed-By: /usr/share/keyrings/htpc-suite.gpg
EOF
cat > "$out/htpc-suite.repo" <<EOF
[htpc-suite]
name=HTPC Suite
baseurl=${HTPC_DNF_REPO:-https://raw.githubusercontent.com/jsphgei-dot/htpc-suite/packages/rpm}/$channel/
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-htpc-suite
EOF
