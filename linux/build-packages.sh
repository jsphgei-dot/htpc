#!/bin/bash
# Builds the rpm and deb packages that put the installer on Fedora and Linux Mint
# Usage: linux/build-packages.sh [--out DIR] with rpmbuild and dpkg-deb installed
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
out=$repo/dist
while [ $# -gt 0 ]; do
    case "$1" in
        --out) out=$(realpath -m "$2"); shift ;;
        *) echo "usage: $0 [--out DIR]" >&2; exit 2 ;;
    esac
    shift
done
for tool in rpmbuild dpkg-deb gpg; do
    command -v "$tool" >/dev/null || { echo "$tool is missing" >&2; exit 1; }
done

# The newest release tag and the commits since it as in v0.6.0-12-gabc1234
described=$(git -C "$repo" describe --tags --match 'v[0-9]*' --long 2>/dev/null || echo v0.0.0-0-g0000000)
release=${described%%-*}
release=${release#v}
rest=${described#*-}
count=${rest%%-*}
commit=${rest#*-}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$work/root
mkdir -p "$root/usr/share/htpc-suite" "$root/usr/bin" "$root/usr/share/applications"
# The same build the suite updates from, so a first install copies it and needs no download
"$repo/tools/build-suite.sh" --out "$work/build" >/dev/null
tar -xzf "$work/build/htpc-suite.tar.gz" -C "$root/usr/share/htpc-suite"

# The suite's own Python with its pinned packages, named as install.sh names it so a first install copies it
[ "$(uname -m)" = x86_64 ] || { echo "the bundled runtime is built for x86_64 only" >&2; exit 1; }
eval "$(grep -E '^RUNTIME_(PY|BUILD|SHA256|URL)=' "$here/install.sh")"
runtime=$root/usr/share/htpc-suite/runtime/cpython-$RUNTIME_PY+$RUNTIME_BUILD-$(sha256sum < "$repo/shared/requirements.txt" | cut -c1-12)
tarball=${HTPC_RUNTIME_CACHE:-$work}/${RUNTIME_URL##*/}
mkdir -p "$(dirname "$tarball")" "$work/python"
echo "$RUNTIME_SHA256  $tarball" | sha256sum -c --quiet - >/dev/null 2>&1 || curl -fsSL --retry 3 "$RUNTIME_URL" -o "$tarball"
echo "$RUNTIME_SHA256  $tarball" | sha256sum -c --quiet -
tar -xzf "$tarball" -C "$work/python"
"$work/python/python/bin/python3" -I -m pip install --quiet --disable-pip-version-check --no-warn-script-location \
    --only-binary=:all: --require-hashes -r "$repo/shared/requirements.txt"
find "$work/python/python" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p "$(dirname "$runtime")"
mv "$work/python/python" "$runtime"

cat > "$root/usr/bin/htpc-suite-setup" <<'EOF'
#!/bin/bash
# Installs HTPC Suite for the user who runs it and passes any linux/install.sh option through such as --uninstall
set -uo pipefail
if [ "$(id -u)" = 0 ]; then
    echo "Run htpc-suite-setup as your own user, not as root. It asks for your password when it needs it." >&2
    exit 1
fi
/usr/share/htpc-suite/linux/install.sh "$@"
status=$?
if [ $status -eq 0 ] && [ $# -eq 0 ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ] && [ -x "$HOME/.local/bin/htpc-suite" ]; then
    echo "Opening HTPC Suite. Turn on the parts you want, and each one sets itself up."
    setsid -f "$HOME/.local/bin/htpc-suite" >/dev/null 2>&1
fi
if [ -n "${HTPC_SETUP_PAUSE:-}" ]; then
    read -rp "Press Enter to close this window. " _
fi
exit $status
EOF
chmod 755 "$root/usr/bin/htpc-suite-setup"

cat > "$root/usr/share/applications/htpc-suite-setup.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=HTPC Suite setup
Comment=Install or update HTPC Suite for your user
Exec=env HTPC_SETUP_PAUSE=1 htpc-suite-setup
Icon=input-gaming
Terminal=true
Categories=Settings;System;
Actions=uninstall;

[Desktop Action uninstall]
Name=Uninstall HTPC Suite
Exec=env HTPC_SETUP_PAUSE=1 htpc-suite-setup --uninstall
EOF

summary="Sets up a PC as a couch gaming PC with Steam, emulators and a shared game folder"
description="Installs the HTPC Suite tray app for the user who runs HTPC Suite setup. Its parts are each turned on or off in its window. Removing this package leaves the suite of each user in place, so run Uninstall HTPC Suite first."
mkdir -p "$out"

# Each package adds its channel's repository, so apt upgrade or dnf upgrade keeps the suite current
channel=${HTPC_CHANNEL:-stable}
case "$channel" in
    nightly) apt_uri=https://github.com/jsphgei-dot/htpc-suite/releases/download/nightly-build/ ;;
    *) apt_uri=https://github.com/jsphgei-dot/htpc-suite/releases/latest/download/ ;;
esac
dnf_uri=${HTPC_DNF_REPO:-https://raw.githubusercontent.com/jsphgei-dot/htpc-suite/packages/rpm}/$channel/

# The deb
deb=$work/deb
cp -al "$root" "$deb"
mkdir -p "$deb/DEBIAN" "$deb/etc/apt/sources.list.d" "$deb/usr/share/keyrings"
gpg --dearmor < "$here/htpc-suite-packages.asc" > "$deb/usr/share/keyrings/htpc-suite.gpg"
cat > "$deb/etc/apt/sources.list.d/htpc-suite.sources" <<EOF
Types: deb
URIs: $apt_uri
Suites: ./
Signed-By: /usr/share/keyrings/htpc-suite.gpg
EOF
echo /etc/apt/sources.list.d/htpc-suite.sources > "$deb/DEBIAN/conffiles"
cat > "$deb/DEBIAN/control" <<EOF
Package: htpc-suite
Version: $release+$count.$commit
Architecture: amd64
Maintainer: HTPC Suite <noreply@github.com>
Depends: bash, python3 (>= 3.11), flatpak, openssh-client
Recommends: git, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libxcb-xkb1, libxkbcommon-x11-0
Homepage: https://github.com/jsphgei-dot/htpc-suite
Description: $summary
 $description
EOF
dpkg-deb --root-owner-group --build "$deb" "$out/htpc-suite.deb" >/dev/null

# The rpm
mkdir -p "$work/rpm" "$root/etc/yum.repos.d" "$root/etc/pki/rpm-gpg"
cp "$here/htpc-suite-packages.asc" "$root/etc/pki/rpm-gpg/RPM-GPG-KEY-htpc-suite"
cat > "$root/etc/yum.repos.d/htpc-suite.repo" <<EOF
[htpc-suite]
name=HTPC Suite
baseurl=$dnf_uri
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-htpc-suite
EOF
cat > "$work/htpc-suite.spec" <<EOF
Name: htpc-suite
Version: $release
Release: $count.$commit
Summary: $summary
License: GPL-3.0-only
URL: https://github.com/jsphgei-dot/htpc-suite
ExclusiveArch: x86_64
AutoReqProv: no
%global debug_package %{nil}
%global __os_install_post %{nil}
%define _build_id_links none
Requires: bash, python3 >= 3.11, flatpak, openssh-clients
Recommends: git-core
%global __brp_mangle_shebangs %{nil}
%global __requires_exclude_from ^/usr/share/htpc-suite/.*$

%description
$description

%install
cp -a $root/. %{buildroot}/

%files
%config(noreplace) /etc/yum.repos.d/htpc-suite.repo
/etc/pki/rpm-gpg/RPM-GPG-KEY-htpc-suite
/usr/bin/htpc-suite-setup
/usr/share/applications/htpc-suite-setup.desktop
/usr/share/htpc-suite
EOF
rpmbuild --quiet -bb --define "_topdir $work/rpm" "$work/htpc-suite.spec"
cp "$work"/rpm/RPMS/x86_64/htpc-suite-*.rpm "$out/htpc-suite.rpm"
echo "built $out/htpc-suite.deb and $out/htpc-suite.rpm ($release, $count commits after it)"
