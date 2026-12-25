#!/bin/bash
# Hermes' pinned uv explicitly uses --managed-python. uv rejects that flag
# together with UV_PYTHON_PREFERENCE (including our normal only-managed value).
# Preserve the scoped managed Python installation/cache and every other setting.
set -eu
unset UV_PYTHON_PREFERENCE
[ "$#" -gt 0 ] || { echo "Hermes command required" >&2; exit 2; }
exec "$@"
