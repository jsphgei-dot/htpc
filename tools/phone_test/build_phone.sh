#!/usr/bin/env bash
# Builds the pretend phone from Moonlight HTPC's own sending code and moonlight-embedded's pairing code
# Usage: build_phone.sh <moonlight-htpc checkout> [out folder]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app=${1:?give the moonlight-htpc checkout}
out=${2:-${XDG_CACHE_HOME:-$HOME/.cache}/htpc-phone-test}
embedded=$out/moonlight-embedded
mkdir -p "$out/lib"
if [ ! -d "$embedded" ]; then
    git clone -q https://github.com/moonlight-stream/moonlight-embedded "$embedded"
    git -C "$embedded" checkout -q 4211b71b6b1e27a6922699694b75f7d87def6e6f
    git -C "$embedded" submodule update -q --init --depth 1 third_party/moonlight-common-c third_party/h264bitstream
fi
# Fedora and Bazzite ship the libraries without their headers, so those come from the packages unpacked here
headers=$out/dev/usr/include
if [ ! -f /usr/include/curl/curl.h ] && [ ! -f "$headers/curl/curl.h" ]; then
    mkdir -p "$out/dev"
    (cd "$out/dev" && dnf download -q --arch x86_64 libcurl-devel expat-devel libuuid-devel opus-devel &&
        for rpm in *.rpm; do rpm2cpio "$rpm" | cpio -idm --quiet; done)
fi
for name in curl expat uuid opus; do
    ln -sf "$(ls /usr/lib64/lib$name.so.* /usr/lib/x86_64-linux-gnu/lib$name.so.* 2>/dev/null | head -1)" "$out/lib/lib$name.so"
done
# The app's htpc_media.c without its Java glue, so the test sends exactly what the app sends
sed '/^#include <jni.h>/d;/^JNIEXPORT/,$d' "$app/app/src/main/jni/moonlight-core/htpc_media.c" |
    sed "s#moonlight-common-c/src/ControlStream.c#ControlStream.c#;s/ || !encryptedControlStream//" > "$out/media.inc"
common=$embedded/third_party/moonlight-common-c
sources=$(ls "$common"/src/*.c | grep -v ControlStream.c)
# shellcheck disable=SC2086
gcc -O1 -w -std=gnu17 -DHAS_SOCKLEN_T=1 -DHAVE_CLOCK_GETTIME=1 -I"$out" -I"$common/src" -I"$common/enet/include" \
    -I"$common/nanors" -I"$common/nanors/deps/obl" -I"$embedded/libgamestream" -I"$embedded/third_party/h264bitstream" \
    -I"$headers" -I"$headers/opus" -I/usr/include/opus -L"$out/lib" "$here/pretend_phone.c" $sources \
    "$common"/enet/{callbacks,compress,host,list,packet,peer,protocol,unix}.c "$common/nanors/rs.c" \
    "$common"/nanors/deps/obl/oblas_{common,lite}.c "$embedded"/libgamestream/{client,http,xml}.c \
    -lcurl -lexpat -luuid -lopus -lssl -lcrypto -lm -lpthread -o "$out/pretend-phone"
ffmpeg -v error -y -f lavfi -i "color=red:s=640x480" -frames:v 1 -q:v 4 "$out/front.jpg"
ffmpeg -v error -y -f lavfi -i "testsrc2=s=640x480" -frames:v 1 -q:v 4 "$out/back.jpg"
echo "Built $out/pretend-phone"
