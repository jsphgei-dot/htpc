#!/bin/bash
# One time setup on the PC that makes releases. Creates a signing key, asks for its passphrase, lists its public key in
# shared/suite/release-signers and turns on signed tags for this checkout. Commit that file in the next release
set -euo pipefail
repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
key=$HOME/.ssh/htpc-release
signers=$repo/shared/suite/release-signers
[ -e "$key" ] || ssh-keygen -t ed25519 -f "$key" -C htpc-release
grep -qF "$(cut -d' ' -f2 "$key.pub")" "$signers" || echo "htpc-release $(cut -d' ' -f1,2 "$key.pub")" >> "$signers"
git -C "$repo" config gpg.format ssh
git -C "$repo" config user.signingkey "$key.pub"
git -C "$repo" config gpg.ssh.allowedSignersFile "$signers"
git -C "$repo" config tag.gpgSign true
echo "Release tags in this checkout are now signed. Back up $key somewhere safe, since a lost key means replacing it in a release"
