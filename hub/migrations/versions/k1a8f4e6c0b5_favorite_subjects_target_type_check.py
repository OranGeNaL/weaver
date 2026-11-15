"""favorite subjects target type check

Revision ID: k1a8f4e6c0b5
Revises: j0f7e3c5d9a4
Create Date: 2027-01-12 12:00:00.000000

`td-enum-residual`: `favorite_subjects.target_type` is read as `app.favorites.TargetType`
(`cast(TargetType, state.target_type)`), but the column held any text. Postgres now rejects a value outside the set:

- `favorite_subjects.target_type` (TargetType: track/album/artist).

Downgrade: `drop_constraint`; rows are not touched.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "k1a8f4e6c0b5"
down_revision: str | None = "j0f7e3c5d9a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAME = "ck_favorite_subjects_target_type"
_TABLE = "favorite_subjects"
_CONDITION = "target_type IN ('track','album','artist')"


def upgrade() -> None:
    op.create_check_constraint(_NAME, _TABLE, _CONDITION)


def downgrade() -> None:
    op.drop_constraint(_NAME, _TABLE, type_="check")
