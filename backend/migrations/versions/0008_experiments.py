"""Immutable experiment definitions. No changes to old rows."""

from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "experiments",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column(
            "project_id", sa.String, sa.ForeignKey("projects.id"), nullable=False
        ),
        *(
            sa.Column(k, sa.String, nullable=False)
            for k in ("name", "run_id", "variable", "created_at")
        ),
        *(
            sa.Column(k, sa.String)
            for k in ("business_version", "pair_key", "arm", "signature")
        ),
        sa.Column("frozen", sa.JSON),
        sa.UniqueConstraint("project_id", "id"),
        sa.UniqueConstraint("project_id", "pair_key", "arm"),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"]
        ),
    )
    op.create_index("ix_experiments_project_id", "experiments", ["project_id"])


def downgrade():
    op.drop_table("experiments")
