"""Optional project-local resource defaults; tasks keep immutable snapshots."""
from alembic import op
import sqlalchemy as sa
revision='0012'; down_revision='0011'; branch_labels=depends_on=None
def upgrade(): op.add_column('projects',sa.Column('profile',sa.JSON(),nullable=True))
def downgrade(): op.drop_column('projects','profile')
