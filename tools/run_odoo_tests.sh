#!/usr/bin/env bash
# Odoo-level tests (seams 2-5) plus the pure ones, in Odoo's own runner. The SF network client is
# faked, so nothing leaves this machine.
#
#   tools/run_odoo_tests.sh                          # whole module
#   tools/run_odoo_tests.sh /delivery_sf_iuop:TestCreateShipment   # one class (--test-tags syntax)
#
# SF_TEST_DB selects the database (default dsi_dev). A missing database is created by INSTALLING
# the module (a fresh install); an existing one is UPGRADED. The pre-created carrier is noupdate
# data, so the test that pins its safe default only passes on a database installed from this
# version - delete the database (or pick a new name) to re-check a fresh install.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RT="${SF_RUNTIME:-$ROOT/../work/odoo-sf-recovery-20261127/runtime}"
DB="${SF_TEST_DB:-dsi_dev}"
LOG="$ROOT/runtime-logs/odoo_tests.log"
mkdir -p "$(dirname "$LOG")"

"$RT/venv/bin/python" "$ROOT/tools/pg.py" start >/dev/null
if [ "$("$RT/venv/bin/python" "$ROOT/tools/pg.py" exists "$DB")" = "yes" ]; then flag="-u"; else flag="-i"; fi

"$ROOT/tools/odoo.sh" -d "$DB" $flag delivery_sf_iuop --without-demo=all \
    --test-tags "${1:-/delivery_sf_iuop}" --stop-after-init --log-level=test >"$LOG" 2>&1
status=$?

echo "--- failures / errors ---"
grep -E -A14 " (FAIL|ERROR): |Traceback" "$LOG" | cut -c1-220 | head -120
echo "--- summary ($flag on $DB) ---"
grep -E "odoo\.tests\.result|tests in [0-9.]+s|Ran [0-9]+ test|CRITICAL" "$LOG" | cut -c1-220 | tail -8
echo "exit status: $status (log: $LOG)"
