#!/usr/bin/env bash
# Part B：在 Docker 內跑 tests/（macOS / Linux / Git Bash）
#   ./run_tests.sh                  跑全部測試
#   ./run_tests.sh tests/test_example.py -q
set -euo pipefail
cd "$(dirname "$0")"
docker image inspect lion-partb >/dev/null 2>&1 || docker build -t lion-partb .
if [ $# -eq 0 ]; then set -- tests -q; fi
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W 2>/dev/null || pwd):/work" -w /work lion-partb pytest -p no:cacheprovider "$@"
