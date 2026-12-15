#!/bin/bash
# Build devkitPro's uam (deko3d's GLSL -> DKSH compiler, zlib licence, Mesa parts MIT) for the Switch, as a static
# library for the deko3d renderer: switch/uam/build/lib/libuam_nx.a and its header switch/uam/build/include/lsw_uam.h.
# The host uam.exe that devkitPro installs is untouched.
# Steps: clone uam at the pinned commit (tag v1.1.0), apply switch/uam/uam_edits.py, meson cross build for the Switch,
# archive every object except the command-line main.
# Needs (devkitPro pacman): meson python python-mako bison flex dkp-toolchain-vars. Run from the devkitPro MSYS shell
# with MSYSTEM=MSYS (meson refuses msys python under MINGW). Usage: switch/tools/build_uam.sh [ninja jobs=2]
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
B=$ROOT/switch/uam/build
JOBS=${1:-2}
UAM_REPO=https://github.com/devkitPro/uam.git
UAM_COMMIT=5a5afc2bae8b55409ab36ba45be63fcb73f68993   # v1.1.0
mkdir -p "$B"
if [ ! -d "$B/src" ]; then
    git clone -q "$UAM_REPO" "$B/src"
fi
git -C "$B/src" checkout -q "$UAM_COMMIT"
python "$ROOT/switch/uam/uam_edits.py" "$B/src"
"$DEVKITPRO/meson-toolchain.sh" switch > "$B/cross.txt"
rm -rf "$B/obj"
meson setup --buildtype=release --cross-file="$B/cross.txt" "$B/obj" "$B/src" > "$B/setup.log"
ninja -C "$B/obj" -j"$JOBS" uam > "$B/ninja.log" 2>&1 || { grep -E 'FAILED|error:' "$B/ninja.log" | head -20; exit 1; }
rm -rf "$B/lib"
mkdir -p "$B/lib"
find "$B/obj/uam.p" -name '*.o' ! -name 'source_main.cpp.o' -print0 | xargs -0 "$DEVKITPRO/devkitA64/bin/aarch64-none-elf-gcc-ar" rcs "$B/lib/libuam_nx.a"
rm -rf "$B/include"
mkdir -p "$B/include"
cp "$B/src/source/lsw_uam.h" "$B/include/"
echo "libuam_nx.a: $(du -h "$B/lib/libuam_nx.a" | cut -f1)"
