"""Prepare a fresh managed Postgres (e.g. Render) for the app, then print the API's URL.

Locally and in docker-compose, db/roles.sql creates the roles. On a managed database there is
no init hook, so the start script runs this as the database owner on every boot:

  1. create `app_user` (login, not the table owner, so row-level security applies) and
     `agent_role` (no login, the agent's narrower role), if they do not exist;
  2. set app_user's password from APP_DB_PASSWORD;
  3. print the connection URL for app_user, which the start script exports as DATABASE_URL.

Needs the owner to have CREATEROLE (managed Postgres owners normally do).
"""

import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import normalize_db_url


def main() -> None:
    owner_url = normalize_db_url(os.environ["MIGRATION_DATABASE_URL"])
    password = os.environ["APP_DB_PASSWORD"]
    quoted = password.replace("'", "''")  # ALTER ROLE takes no bind parameters

    with create_engine(owner_url).begin() as conn:
        conn.execute(
            text(
                """
                DO $$
                BEGIN
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                    CREATE ROLE app_user LOGIN;
                  END IF;
                  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_role') THEN
                    CREATE ROLE agent_role NOLOGIN;
                  END IF;
                END
                $$;
                """
            )
        )
        conn.exec_driver_sql(f"ALTER ROLE app_user WITH LOGIN PASSWORD '{quoted}'")
        conn.execute(text("GRANT agent_role TO app_user"))
        print("bootstrap: roles ready", file=sys.stderr)

    app_url = make_url(owner_url).set(username="app_user", password=password)
    print(app_url.render_as_string(hide_password=False))


if __name__ == "__main__":
    main()
