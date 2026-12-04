from alembic import op
import sqlalchemy as sa
revision='0005';down_revision='0004';branch_labels=depends_on=None

def identity(): return [sa.Column('id',sa.String,primary_key=True),sa.Column('project_id',sa.String,sa.ForeignKey('projects.id'),nullable=False),sa.UniqueConstraint('project_id','id')]
def upgrade():
    op.create_table('prompts',*identity(),sa.Column('name',sa.String,nullable=False),sa.Column('draft',sa.String));op.create_index('ix_prompts_project_id','prompts',['project_id'])
    op.create_table('prompt_versions',*identity(),sa.Column('prompt_id',sa.String,nullable=False),sa.Column('number',sa.Integer,nullable=False),sa.Column('content',sa.String,nullable=False),sa.ForeignKeyConstraint(['project_id','prompt_id'],['prompts.project_id','prompts.id']),sa.UniqueConstraint('prompt_id','number'));op.create_index('ix_prompt_versions_project_id','prompt_versions',['project_id'])
def downgrade():
    op.drop_table('prompt_versions');op.drop_table('prompts')
