#!/usr/bin/env python3
"""Start / stop the embedded PostgreSQL used by the local Odoo tests (nothing installed system-wide).

    pg.py start          # prints the connection URI; the server keeps running
    pg.py stop
    pg.py exists <db>    # prints yes / no

The runtime (Odoo 18 source, virtualenv, database files) is shared and located by SF_RUNTIME.
"""
import os
import pathlib
import sys

import pgserver

RUNTIME = pathlib.Path(os.environ.get(
    "SF_RUNTIME",
    pathlib.Path(__file__).resolve().parents[2] / "work" / "odoo-sf-recovery-20261127" / "runtime"))
PGDATA = RUNTIME / "pgdata"


def main(arguments):
    command = arguments[0] if arguments else ""
    if command == "start":
        server = pgserver.get_server(PGDATA, cleanup_mode=None)
        # Odoo refuses the 'postgres' superuser, so give it a plain role that may create databases.
        server.psql(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odoo') "
            "THEN CREATE ROLE odoo LOGIN CREATEDB; END IF; END $$;"
        )
        print(server.get_uri())
    elif command == "stop":
        pgserver.get_server(PGDATA, cleanup_mode="stop").cleanup()
        print("stopped")
    elif command == "exists" and len(arguments) == 2:
        server = pgserver.get_server(PGDATA, cleanup_mode=None)
        found = server.psql("SELECT 1 FROM pg_database WHERE datname = '%s';" % arguments[1].replace("'", ""))
        print("yes" if "(1 row)" in found else "no")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
