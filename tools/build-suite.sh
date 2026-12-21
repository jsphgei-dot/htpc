#!/bin/bash
# Packs the committed suite into htpc-suite.tar.gz with a BUILD.json naming its commit, the build every PC updates from
# Usage: tools/build-suite.sh [--out DIR]
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
out=$repo/dist
while [ $# -gt 0 ]; do
    case "$1" in
        --out) out=$(realpath -m "$2"); shift ;;
        *) echo "usage: $0 [--out DIR]" >&2; exit 2 ;;
    esac
    shift
done

work=$(mktemp -d)
chmod 755 "$work"
trap 'rm -rf "$work"' EXIT
git -C "$repo" ls-files -z linux shared windows | grep -zv -e '/tests/' -e '\.map$' | tar -C "$repo" --null -T - -cf - | tar -C "$work" -xf -
version=$(git -C "$repo" describe --tags --match 'v[0-9]*' --always)
echo "$version" > "$work/VERSION"
python3 -c 'import json, sys; print(json.dumps({"commit": sys.argv[1], "count": int(sys.argv[2]), "version": sys.argv[3], "channel": sys.argv[4]}))' \
    "$(git -C "$repo" rev-parse HEAD)" "$(git -C "$repo" rev-list --count HEAD)" "$version" "${HTPC_CHANNEL:-stable}" > "$work/BUILD.json"
mkdir -p "$out"
tar -C "$work" -czf "$out/htpc-suite.tar.gz" .
cp "$work/BUILD.json" "$out/BUILD.json"
echo "built $out/htpc-suite.tar.gz ($(du -h "$out/htpc-suite.tar.gz" | cut -f1)) at $version"
