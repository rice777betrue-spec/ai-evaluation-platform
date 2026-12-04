from alembic import op
import sqlalchemy as sa
revision='0007';down_revision='0006';branch_labels=depends_on=None
fields=[('test_cases','references'),('turn_results','material_snapshot')]
def upgrade():
    for table,name in fields:op.add_column(table,sa.Column(name,sa.JSON()))
def downgrade():
    for table,name in reversed(fields):op.drop_column(table,name)
