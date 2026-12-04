"""Nullable scoring evidence: never infer numeric values for historical rows."""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = depends_on = None
fields = {'provider': sa.String, 'judge_config': sa.JSON, 'score': sa.Float,
          'duration_ms': sa.Float, 'error_code': sa.String}


def upgrade():
    for name, kind in fields.items():
        op.add_column('metric_results', sa.Column(name, kind(), nullable=True))


def downgrade():
    for name in reversed(fields):
        op.drop_column('metric_results', name)
