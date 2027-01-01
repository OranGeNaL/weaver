"""embedding vector store (pgvector): spaces, vectors, atomic snapshot digest

Revision ID: l2b9a5f7d1c6
Revises: k1a8f4e6c0b5
Create Date: 2027-01-01 14:00:00.000000

The `vector` extension is optional, like `pg_trgm`: a stock `postgres:17` image has no extension files. The
extension and the two tables are created only when `vector` is available; otherwise the migration logs a warning
and leaves the schema without them. The Hub then degrades the sound feature to `sim: null` and the taste map to
`reason: pgvector_unavailable`. `alembic upgrade head` never fails on the missing extension.

The target Postgres image is `pgvector/pgvector:pg17` (see docker-compose.yml).
"""

import logging
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "l2b9a5f7d1c6"
down_revision: str | None = "k1a8f4e6c0b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger("alembic.runtime.migration")


def _vector_ready() -> bool:
    """Install the extension when its files are present; return whether the schema can use `vector`."""
    bind = op.get_bind()
    available = bind.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first()
    if available is None:
        log.warning("расширение vector недоступно: таблицы embeddings не созданы, звуковой признак деградирует")
        return False
    try:
        # autocommit: a failed CREATE EXTENSION must not abort the migration transaction
        with op.get_context().autocommit_block():
            op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    except Exception as exc:
        log.warning("расширение vector не установлено (%r): таблицы embeddings не созданы", exc)
        return False
    return True


def upgrade() -> None:
    if not _vector_ready():
        return
    op.execute(
        """
        CREATE TABLE embedding_spaces (
            id varchar(64) NOT NULL,
            model varchar(256) NOT NULL,
            geometry_version integer NOT NULL,
            snapshot_digest varchar(64),
            state varchar(16) NOT NULL DEFAULT 'pending',
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_embedding_spaces PRIMARY KEY (id),
            CONSTRAINT uq_embedding_spaces_model_geometry UNIQUE (model, geometry_version)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE embeddings (
            space_id varchar(64) NOT NULL REFERENCES embedding_spaces(id) ON DELETE CASCADE,
            key varchar(300) NOT NULL,
            track_uid varchar(36),
            blob_sha256 varchar(64),
            model varchar(256) NOT NULL,
            vector vector NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_embeddings_space_key PRIMARY KEY (space_id, key)
        )
        """
    )
    # btree (space_id, key) is the primary key above: exact similarity scans by space_id + explicit key list.
    # HNSW/IVFFlat are conditional (design.md section 7) and not created here; no ANN index for the key-list path.


def downgrade() -> None:
    try:
        with op.get_context().autocommit_block():
            op.execute("DROP TABLE IF EXISTS embeddings")
            op.execute("DROP TABLE IF EXISTS embedding_spaces")
            op.execute("DROP EXTENSION IF EXISTS vector")
    except Exception as exc:
        log.warning("таблицы/расширение vector не удалены: %r", exc)
