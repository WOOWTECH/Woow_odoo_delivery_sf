#!/usr/bin/env bash
# Run odoo-bin against the isolated test runtime. Usage: tools/odoo.sh <odoo-bin arguments>
#
# The addons path holds Odoo's own addons and THIS project's addons only - no vendor module is
# on it, so a database built with this script proves the module needs nothing else.
# Starts the embedded PostgreSQL if it is not running; the source tree stays free of bytecode.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RT="${SF_RUNTIME:-$ROOT/../work/odoo-sf-recovery-20261127/runtime}"
PY="$RT/venv/bin/python"
export PYTHONDONTWRITEBYTECODE=1 SF_RUNTIME="$RT"

URI=$("$PY" "$ROOT/tools/pg.py" start)
HOST=$(printf '%s' "$URI" | sed -E 's/.*host=([^&]+).*/\1/')

exec "$PY" "$RT/odoo-18.0/odoo-bin" \
  --addons-path="$RT/odoo-18.0/addons,$ROOT/addons" \
  --data-dir="$RT/odoo-data" \
  --db_host="$HOST" --db_user=odoo \
  "$@"
