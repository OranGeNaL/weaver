"""instance settings overrides and audit

Revision ID: l2b9c5f7d1e6
Revises: k1a8f4e6c0b5
Create Date: 2027-01-01 12:00:00.000000

`add-instance-settings-admin`: the admin panel keeps non-secret overrides of `AppConfig` in Postgres, together with
an optimistic global revision and an append-only audit/rollback history:

- `instance_settings_state` — the singleton row (`id = 1`, `revision = 0`) used for locking and the global revision;
- `instance_settings_overrides` — one row per allowlisted dotted key (`value` JSONB, revision, author, timestamp);
- `instance_settings_history` — one row per revision: action (`set`/`reset`/`rollback`), changed keys, the full
  overrides snapshot for an exact rollback, actor id and username snapshot, comment, time.

Existing tables and data are untouched. Downgrade drops the three tables in reverse order.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "l2b9c5f7d1e6"
down_revision: str | None = "k1a8f4e6c0b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instance_settings_state",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "instance_settings_overrides",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "instance_settings_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_username", sa.String(length=128), nullable=False),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("action IN ('set','reset','rollback')", name="ck_instance_settings_history_action"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("revision", name="uq_instance_settings_history_revision"),
    )
    op.create_index(
        "ix_instance_settings_history_revision",
        "instance_settings_history",
        [sa.text("revision DESC")],
    )
    op.execute("INSERT INTO instance_settings_state (id, revision) VALUES (1, 0)")


def downgrade() -> None:
    op.drop_index("ix_instance_settings_history_revision", table_name="instance_settings_history")
    op.drop_table("instance_settings_history")
    op.drop_table("instance_settings_overrides")
    op.drop_table("instance_settings_state")
