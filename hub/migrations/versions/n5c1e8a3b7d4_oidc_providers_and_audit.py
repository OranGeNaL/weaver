"""oidc providers and audit

Revision ID: n5c1e8a3b7d4
Revises: m4a7d2e9c1b3
Create Date: 2027-01-01 20:30:00.000000

Admin-managed OIDC providers in separate Postgres tables:

- `oidc_providers_state` — singleton `id = 1` for the global revision and writer lock;
- `oidc_providers` — one row per provider override (secret only as Fernet ciphertext `client_secret_enc`);
- `oidc_provider_history` — append-only audit without secrets (nonsecret `changes`, `snapshot`, actor, comment).

Existing tables and data are untouched. Downgrade drops the three tables in reverse order.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "n5c1e8a3b7d4"
down_revision: str | None = "m4a7d2e9c1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "oidc_providers_state",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "oidc_providers",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_secret_enc", sa.Text(), nullable=True),
        sa.Column("scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("discovery_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("name"),
    )
    op.create_table(
        "oidc_provider_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("provider_name", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_username", sa.String(length=128), nullable=False),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("action IN ('create','update','delete')", name="ck_oidc_provider_history_action"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("revision", name="uq_oidc_provider_history_revision"),
    )
    op.create_index(
        "ix_oidc_provider_history_revision",
        "oidc_provider_history",
        [sa.text("revision DESC")],
    )
    op.execute("INSERT INTO oidc_providers_state (id, revision) VALUES (1, 0)")


def downgrade() -> None:
    op.drop_index("ix_oidc_provider_history_revision", table_name="oidc_provider_history")
    op.drop_table("oidc_provider_history")
    op.drop_table("oidc_providers")
    op.drop_table("oidc_providers_state")
