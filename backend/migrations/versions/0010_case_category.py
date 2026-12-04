"""Optional capability category; old cases and frozen snapshots stay unclassified."""
from alembic import op
import sqlalchemy as sa
revision='0010';down_revision='0009';branch_labels=depends_on=None
def upgrade():op.add_column('test_cases',sa.Column('category',sa.String(),nullable=True))
def downgrade():op.drop_column('test_cases','category')
