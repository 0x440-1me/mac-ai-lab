#!/bin/bash
set -euo pipefail
REPO="$(cd -P -- "$(dirname -- "$0")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' 'Python 3 is required. On a new Mac run xcode-select --install, then rerun this script.' >&2
  exit 1
fi
exec python3 -B "$REPO/labctl.py" install "$@"
