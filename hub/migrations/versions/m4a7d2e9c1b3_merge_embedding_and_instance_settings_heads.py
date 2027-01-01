"""merge embedding vector store and instance settings heads

Revision ID: m4a7d2e9c1b3
Revises: l2b9a5f7d1c6, l2b9c5f7d1e6
Create Date: 2027-01-01 19:00:00.000000

The two parallel changes (`embedder-vector-store` and `add-instance-settings-admin`) both branched from
`k1a8f4e6c0b5`; this empty merge revision reunites the alembic heads so `alembic upgrade head` runs both.
"""

from collections.abc import Sequence

revision: str = "m4a7d2e9c1b3"
down_revision: str | Sequence[str] | None = ("l2b9a5f7d1c6", "l2b9c5f7d1e6")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
