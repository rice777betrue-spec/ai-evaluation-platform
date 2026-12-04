"""Nullable author-declared requirements; never backfill historical evidence."""
from alembic import op
import sqlalchemy as sa
revision='0011'; down_revision='0010'; branch_labels=depends_on=None
def upgrade(): op.add_column('test_cases',sa.Column('spec',sa.JSON(),nullable=True))
def downgrade(): op.drop_column('test_cases','spec')
