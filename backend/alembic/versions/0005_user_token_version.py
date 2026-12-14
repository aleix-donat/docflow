"""token version on users

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-14

Lets the server end a user's sessions: logging out or changing a password raises the number, and a token
issued with an older number is refused. Existing tokens carry no number and count as 0, so they keep working
until the user logs out or the token expires.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("token_version", sa.Integer(), nullable=False, server_default=sa.text("0")))


def downgrade() -> None:
    op.drop_column("users", "token_version")
