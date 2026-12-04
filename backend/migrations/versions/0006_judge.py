from alembic import op
import sqlalchemy as sa
revision='0006';down_revision='0005';branch_labels=depends_on=None

def upgrade(): op.add_column('projects',sa.Column('judge_settings',sa.JSON()))
def downgrade(): op.drop_column('projects','judge_settings')
