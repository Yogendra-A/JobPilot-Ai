"""Add local application draft families and revisions."""
from alembic import op

from backend.app.schema_v4 import drafts, metadata, versions

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata.create_all(op.get_bind(), tables=[drafts, versions], checkfirst=False)


def downgrade() -> None:
    metadata.drop_all(op.get_bind(), tables=[drafts, versions], checkfirst=False)

