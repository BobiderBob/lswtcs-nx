#!/bin/bash
# Mesa with profile-guided optimisation (log150). Mesa's worker thread spends 60 % of its time in Mesa's own code and the
# render thread another 11 % (run 112, hwprof by library); Mesa was built -O2 without a profile. This builds the tree that
# tools/build_mesa.sh unpacked and edited (run that first) a second time, with GCC's profile flags, the same way the game
# code and runtime are built (CMakeLists.txt, LSW_PGO):
#
#   generate: counters in the section gcov_info (-fprofile-info-section), streamed with the game's by source/lsw_pgo.cpp
#             once the instrumented NRO links this Mesa;
#   use:      -fprofile-use with the merged .gcda files (tools/pgo_merge.py).
#
# Both modes build in mesa/bp, a short fixed folder: each .gcda name holds the build folder's path, so generate and use must
# share it, and Windows tools stop at 259 characters. Installs to mesa/build/install-pgo-<mode>; point a CMake build folder at
# it with -DLSW_MESA_CACHE_LIB=<that>/opt/devkitpro/portlibs/switch/lib. The plain Mesa (mesa/build/install) is untouched.
#
# Usage: switch/tools/build_mesa_pgo.sh generate|use PROFILE_DIR [ninja jobs=2]
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
MODE=$1
PROFILE=$(cd "$2" && pwd -W)
JOBS=${3:-2}
SRC=$ROOT/switch/mesa/build/src/mesa-20.1.0-rc3
BP=$ROOT/switch/mesa/bp
case "$MODE" in
    generate) FLAGS="'-fprofile-generate=$PROFILE','-fprofile-update=single','-fno-profile-values','-fprofile-info-section=gcov_info'" ;;
    use) FLAGS="'-fprofile-use=$PROFILE','-fprofile-correction','-fprofile-partial-training','-fno-profile-values','-Wno-missing-profile','-Wno-coverage-mismatch'" ;;
    *) echo "usage: $0 generate|use PROFILE_DIR [jobs]"; exit 2 ;;
esac
[ -f "$SRC/build/build.ninja" ] || { echo "run switch/tools/build_mesa.sh first (no plain Mesa build in $SRC/build)"; exit 1; }
# A fresh configure each time: the cross file is read only at setup. devkitPro's meson-cross.sh writes the cross file and
# runs meson setup; here the same two steps, with the profile flags added to the cross file's c_args and cpp_args.
rm -rf "$BP"
W=$(cd "$SRC" && pwd -W)
BW=$(mkdir -p "$BP" && cd "$BP" && pwd -W)
rmdir "$BP"
INST=$(cd "$ROOT/switch/mesa/build" && pwd -W)/install-pgo-$MODE
rm -rf "$ROOT/switch/mesa/build/install-pgo-$MODE"
cat > "$SRC/../pgo_setup.sh" <<EOF2
set -e
cd "\$(cygpath -u '$W')"
/opt/devkitpro/meson-toolchain.sh switch > ../crossfile-pgo.txt
sed -i -e "s|^c_args = \\[\\(.*\\)\\]\$|c_args = [\\1,$FLAGS]|" -e "s|^cpp_args = \\[\\(.*\\)\\]\$|cpp_args = [\\1,$FLAGS]|" ../crossfile-pgo.txt
grep -c fprofile ../crossfile-pgo.txt
meson setup --buildtype=plain --cross-file=../crossfile-pgo.txt --default-library=static \\
  --prefix="\$(/opt/devkitpro/portlibs_prefix.sh switch)" --libdir=lib "\$(cygpath -u '$BW')" -Db_ndebug=true -Dshader-cache=true
ninja -C "\$(cygpath -u '$BW')" -j$JOBS
DESTDIR="\$(cygpath -u '$INST')" ninja -C "\$(cygpath -u '$BW')" install
EOF2
MSYSTEM=MSYS /c/devkitPro/msys2/usr/bin/bash.exe -l "$(cd "$SRC/.." && pwd -W)/pgo_setup.sh"
echo "[build_mesa_pgo] $MODE: installed to $INST"
