"""security hardening: rate_limits, source_map owner, assistant budget, library_audit

Revision ID: p9c2e6a4d8b7
Revises: n5c1e8a3b7d4
Create Date: 2027-01-01 22:30:00.000000

- `rate_limits` — atomic fixed-window counters in Postgres;
- `source_map.user_id` in the primary key (per-user import cache);
- `assistant_daily_usage.tokens`/`cost_usd` — LLM budget counters;
- `library_audit` — audit trail of destructive library operations.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "p9c2e6a4d8b7"
down_revision: str | None = "n5c1e8a3b7d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rate_limits",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_rate_limits_updated_at", "rate_limits", ["updated_at"])

    op.add_column("source_map", sa.Column("user_id", sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint("source_map_pkey", "source_map", type_="primary")
    op.create_primary_key("source_map_pkey", "source_map", ["source", "kind", "external_id", "user_id"])

    op.add_column("assistant_daily_usage", sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("assistant_daily_usage", sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"))

    op.create_table(
        "library_audit",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("details_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("library_audit")
    op.drop_column("assistant_daily_usage", "cost_usd")
    op.drop_column("assistant_daily_usage", "tokens")
    # keep one row per old primary key so the old constraint can be restored
    op.execute(
        """
        DELETE FROM source_map a
        USING source_map b
        WHERE a.source = b.source
          AND a.kind = b.kind
          AND a.external_id = b.external_id
          AND a.ctid > b.ctid
        """
    )
    op.drop_constraint("source_map_pkey", "source_map", type_="primary")
    op.create_primary_key("source_map_pkey", "source_map", ["source", "kind", "external_id"])
    op.drop_column("source_map", "user_id")
    op.drop_index("ix_rate_limits_updated_at", table_name="rate_limits")
    op.drop_table("rate_limits")
