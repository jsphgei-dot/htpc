#!/bin/bash
# Writes the signed index that makes DIR a flat apt repository for the htpc-suite.deb in it
# Usage: tools/apt-index.sh DIR with apt-ftparchive installed and the signing key in gpg's keyring
set -euo pipefail

dir=$(realpath "$1")
idx=$(mktemp -d)
trap 'rm -rf "$idx"' EXIT
(cd "$dir" && apt-ftparchive packages htpc-suite.deb) > "$idx/Packages"
gzip -9kn "$idx/Packages"
mkdir "$idx/files"
mv "$idx/Packages" "$idx/Packages.gz" "$idx/files/"
(cd "$idx/files" && apt-ftparchive -o APT::FTPArchive::Release::Origin="HTPC Suite" -o APT::FTPArchive::Release::Label="HTPC Suite" release .) > "$idx/Release"
mv "$idx/Release" "$idx/files/"
gpg --batch --yes --clearsign -o "$idx/files/InRelease" "$idx/files/Release"
gpg --batch --yes --armor --detach-sign -o "$idx/files/Release.gpg" "$idx/files/Release"
mv "$idx"/files/* "$dir/"
echo "wrote the apt index in $dir"
