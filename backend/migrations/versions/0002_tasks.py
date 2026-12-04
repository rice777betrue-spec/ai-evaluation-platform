"""Durable task queue; retain all legacy result identifiers and child rows."""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = depends_on = None
names = {'uq': 'uq_%(table_name)s_%(column_0_name)s'}


def upgrade():
    with op.batch_alter_table('runs') as b:
        b.add_column(sa.Column('client_key', sa.String()))
        b.add_column(sa.Column('request_hash', sa.String()))
        b.add_column(sa.Column('lifecycle', sa.String(), nullable=False, server_default='completed'))
        b.create_unique_constraint('uq_run_client_key', ['project_id', 'client_key'])
    op.execute("UPDATE runs SET lifecycle='interrupted' WHERE execution IN ('running','unknown')")
    with op.batch_alter_table('case_results', naming_convention=names) as b:
        b.drop_constraint('uq_case_results_run_id', type_='unique')
        b.alter_column('case_id', existing_type=sa.String(), nullable=True)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM runs WHERE client_key IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('Downgrade would discard task semantics; restore a pre-upgrade backup')
    with op.batch_alter_table('case_results') as b:
        b.alter_column('case_id', existing_type=sa.String(), nullable=False)
        b.create_unique_constraint('uq_case_results_run_id', ['run_id'])
    with op.batch_alter_table('runs') as b:
        b.drop_constraint('uq_run_client_key', type_='unique')
        for name in ('client_key','request_hash','lifecycle'):
            b.drop_column(name)
