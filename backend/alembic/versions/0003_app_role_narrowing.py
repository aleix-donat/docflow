"""narrow the application role (PostgreSQL)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11

The deployment's default privileges give app_user SELECT/INSERT/UPDATE/DELETE on every table the
migration role creates. Two of those are not needed by the application:

* alembic_version: a compromised API could rewrite the recorded schema version, so a later
  `alembic upgrade` would skip or repeat migrations.
* UPDATE/DELETE on audit_events: already rejected by the 0002 trigger; revoking the grant means the
  role itself has no right to try (defence in depth).

Does nothing where the app_user role does not exist (SQLite, or a database without the
deploy/db-init role).
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _if_app_role(sql: str) -> str:
    return f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                {sql}
            END IF;
        END
        $$;
    """


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(_if_app_role(
        "REVOKE ALL ON TABLE alembic_version FROM app_user; "
        "REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_events FROM app_user;"
    ))


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(_if_app_role(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE alembic_version TO app_user; "
        "GRANT UPDATE, DELETE ON TABLE audit_events TO app_user;"
    ))
