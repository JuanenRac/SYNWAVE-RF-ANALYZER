#!/usr/bin/env bash
# SYNWAVE - tests/chain/build_others.sh. Copyright (C) 2026 JuanenRac (Electro Hobby 3D). GPL-3.0-or-later.
# Fetches and builds, outside this repository, the two demodulators of others that the bench runs as black boxes to
# compare results. None of their code is read into, copied into or shipped with this repository.
#   build_others.sh DIRECTORY     needs git, gcc, g++, cmake, make, librtlsdr, fftw3, libsndfile and libsamplerate
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$1"
cd "$1"
out="$PWD"

fetch() { # repository directory commit
  git init -q "$2"
  git -C "$2" fetch -q --depth 1 "https://github.com/$1" "$3"
  git -C "$2" checkout -q FETCH_HEAD
}
fetch linuxstb/dabtools dabtools 5bd48c704f99bed058200d4a621ecd1a3a46c150
fetch JvanKatwijk/eti-stuff eti-stuff c9477351aec46495f63f0a01ce7a8b8639ff3cf7

make -s -C dabtools/src dab2eti >/dev/null
cmake -S eti-stuff/eti-cmdline -B eti-build -DRAWFILES=ON -DCMAKE_BUILD_TYPE=Release >/dev/null
cmake --build eti-build -j 2 >/dev/null
gcc -O2 -Wall -Wextra -Werror -shared -fPIC -o rtlsdr_file.so "$here/rtlsdr_file.c" -lm

cat > dab2eti_file.sh <<SCRIPT
#!/bin/sh
# dab2eti fed with the recording given as argument.
IQ_FILE="\$1" LD_PRELOAD="$out/rtlsdr_file.so" exec "$out/dabtools/src/dab2eti" 218640000 100
SCRIPT
chmod +x dab2eti_file.sh
