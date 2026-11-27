#!/usr/bin/env bash
# Tests that need neither Odoo nor a database nor a network: the rules (seam 1) and the SF client
# against a fake SF server (seam 6). Usage: tools/run_pure_tests.sh [-v]
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RT="${SF_RUNTIME:-$ROOT/../work/odoo-sf-recovery-20261127/runtime}"
export PYTHONDONTWRITEBYTECODE=1

status=0
for pattern in 'test_sf_rules.py' 'test_sf_client.py'; do
  echo "== $pattern"
  "$RT/venv/bin/python" -I -B -m unittest discover \
    -s "$ROOT/addons/delivery_sf_iuop/tests" -p "$pattern" "$@" || status=1
done
exit $status
