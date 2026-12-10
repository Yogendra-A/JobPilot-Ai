from alembic import op
from backend.app.schema_v8 import metadata

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(op.get_bind())


def downgrade():
    metadata.drop_all(op.get_bind())
