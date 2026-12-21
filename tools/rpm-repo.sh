#!/bin/bash
# Signs DIR/htpc-suite.rpm and writes signed dnf repository metadata for it into OUT, with the rpm served from BASEURL
# Usage: tools/rpm-repo.sh DIR OUT BASEURL with rpmsign, createrepo_c and the signing key in gpg's keyring
set -euo pipefail

dir=$(realpath "$1")
out=$(realpath -m "$2")
base=$3
key=$(gpg --list-secret-keys --with-colons | awk -F: '/^fpr/ {print $10; exit}')
rpmsign --define "_gpg_name $key" --define "__gpg $(command -v gpg)" --addsign "$dir/htpc-suite.rpm" >/dev/null
rm -rf "$out"
mkdir -p "$out"
ln "$dir/htpc-suite.rpm" "$out/htpc-suite.rpm"
createrepo_c --quiet --baseurl "$base" "$out"
rm "$out/htpc-suite.rpm"
gpg --batch --yes --armor --detach-sign -o "$out/repodata/repomd.xml.asc" "$out/repodata/repomd.xml"
echo "wrote the dnf repository metadata in $out"
