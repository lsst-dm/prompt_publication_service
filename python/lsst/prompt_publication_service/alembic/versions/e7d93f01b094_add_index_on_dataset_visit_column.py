"""Add index on dataset visit column

Revision ID: e7d93f01b094
Revises: cfd2f982c01a
Create Date: 2026-12-11 10:59:44.729302

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7d93f01b094"
down_revision: str | Sequence[str] | None = "cfd2f982c01a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(op.f("ix_dataset_visit"), "dataset", ["visit"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_dataset_visit"), table_name="dataset")
