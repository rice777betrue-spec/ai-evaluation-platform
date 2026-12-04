"""Metric authoring state. Historical version rows remain unchanged."""
from alembic import op
import sqlalchemy as sa
revision='0004'; down_revision='0003'; branch_labels=depends_on=None

def upgrade(): op.add_column('metrics',sa.Column('draft',sa.JSON(),nullable=True))
def downgrade(): op.drop_column('metrics','draft')
