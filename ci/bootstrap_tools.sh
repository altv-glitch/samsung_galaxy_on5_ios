#!/bin/bash
# Builds the HOST tools needed to compile XNU (32-bit ARM) on a Linux machine:
#   - Apple ld64 + cctools (armv7-apple-darwin-ld, ...) from cctools-port   -> $WORK/tools/bin
#   - Apple `config` tool (SETUP/config)                                     -> $WORK/xnubuild/SETUP/config/config
#   - migcom (Mach Interface Generator)                                      -> $WORK/tools/migcom
# Usage: WORK=/path ci/bootstrap_tools.sh      (needs sudo for `make install` of libdispatch)
set -euo pipefail
WORK=${WORK:-$PWD/work}
mkdir -p "$WORK/src" "$WORK/tools/bin" "$WORK/xnubuild/SETUP/config"
cd "$WORK/src"
NPROC=$(nproc)

clone() { [ -d "$2/.git" ] || git clone --depth 1 ${3:+--branch "$3"} "$1" "$2"; }
clone https://github.com/apple-oss-distributions/xnu.git xnu xnu-4570.71.2
clone https://github.com/apple-oss-distributions/bootstrap_cmds.git bootstrap_cmds
clone https://github.com/b-man/xnu-deps-linux.git xnu-deps-linux
clone https://github.com/tpoechtrager/cctools-port.git cctools-port
clone https://github.com/swiftlang/swift-corelibs-libdispatch.git libdispatch

[ -e /bin/csh ] || sudo ln -sf /bin/tcsh /bin/csh   # doconf is a csh script

echo "::group::libdispatch"
if [ ! -f /usr/local/lib/libdispatch.so ]; then
  cmake -S libdispatch -B libdispatch/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DENABLE_SWIFT=OFF -DBUILD_TESTING=OFF \
    -DCMAKE_INSTALL_PREFIX=/usr/local -DINSTALL_PRIVATE_HEADERS=OFF
  ninja -C libdispatch/build
  sudo ninja -C libdispatch/build install
  sudo ldconfig
fi
echo "::endgroup::"

echo "::group::cctools-port (ld64, armv7)"
if [ ! -x "$WORK/tools/bin/armv7-apple-darwin-ld" ]; then
  mkdir -p cctools-port/cctools/build
  (cd cctools-port/cctools/build &&
   CC=clang CXX=clang++ ../configure --prefix="$WORK/tools" --target=armv7-apple-darwin &&
   make -j"$NPROC" && make install)
fi
echo "::endgroup::"

echo "::group::Apple config tool"
S=$WORK/src/xnu/SETUP/config
T=$WORK/xnubuild/setup_tmp; mkdir -p "$T"; cd "$T"
bison -y -d -d -o parser.c "$S/parser.y"
flex --header-file=lexer.yy.h -o lexer.yy.c "$S/lexer.l"
for f in externs main mkheaders mkioconf mkmakefile openp searchp; do
  clang -w -g -O0 -I"$S" -I. -DYY_NO_INPUT -c "$S/$f.c" -o $f.o
done
clang -w -O0 -I"$S" -I. -DYY_NO_INPUT -c lexer.yy.c -o lexer.yy.o
clang -w -O0 -I"$S" -I. -c parser.c -o parser.o
clang -o "$WORK/xnubuild/SETUP/config/config" ./*.o
echo "::endgroup::"

echo "::group::migcom"
D=$WORK/src/xnu-deps-linux
MT=$WORK/src/bootstrap_cmds/migcom.tproj
# xnu-deps-linux ships 32-bit typedefs; on an LP64 host int64_t must be `long`
python3 - "$D/include/arm/_types.h" <<'EOF'
import re, sys
p = sys.argv[1]; s = open(p).read()
if '__LP64__' not in s:
    s = re.sub(r'typedef (unsigned )?long long(\s+)(__u?int64_t);',
               lambda m: '#ifdef __LP64__\ntypedef %slong%s%s;\n#else\ntypedef %slong long%s%s;\n#endif' %
               (m.group(1) or '', m.group(2), m.group(3), m.group(1) or '', m.group(2), m.group(3)), s)
    open(p, 'w').write(s)
EOF
M=$WORK/xnubuild/migbuild; mkdir -p "$M"; cd "$M"
bison -y -d -o parser.c "$MT/parser.y"
flex -o lexxer.c "$MT/lexxer.l"
ln -sf parser.h y.tab.h
H="-w -O1 -std=gnu89 -D_GNU_SOURCE -D_DEFAULT_SOURCE -DMIG_VERSION=\"mig-latest\" -D__arm__ -D_OS_OSBYTEORDERI386_H -D_OS__OSBYTEORDERI386_H -DARM -D__LITTLE_ENDIAN__ -I$D/include -include $D/include/compat.h -include sys/types.h -I$MT -I."
for f in error global header routine server statement string type user utils mig; do
  clang $H -c "$MT/$f.c" -o $f.o
done
clang $H -c parser.c -o parser.o
clang $H -c lexxer.c -o lexxer.o
clang -o "$WORK/tools/migcom" ./*.o
echo "::endgroup::"

ls -la "$WORK/tools/migcom" "$WORK/xnubuild/SETUP/config/config" "$WORK/tools/bin/armv7-apple-darwin-ld"
