#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
ctest --test-dir build -C Debug --output-on-failure
python -m unittest discover -s tests -v
