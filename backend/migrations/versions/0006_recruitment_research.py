from alembic import op
from backend.app.schema_v6 import research

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    research.create(op.get_bind())


def downgrade():
    research.drop(op.get_bind())

