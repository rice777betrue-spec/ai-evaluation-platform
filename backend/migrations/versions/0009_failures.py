"""Failure evidence and append-only manual rerun links."""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = depends_on = None


def scoped(name, cols, refs, unique):
    op.create_table(
        name,
        sa.Column("id", sa.String, primary_key=True),
        sa.Column(
            "project_id", sa.String, sa.ForeignKey("projects.id"), nullable=False
        ),
        *cols,
        sa.UniqueConstraint("project_id", "id"),
        sa.UniqueConstraint("project_id", *unique),
        *(
            sa.ForeignKeyConstraint(
                ["project_id", col], [table + ".project_id", table + ".id"]
            )
            for col, table in refs
        ),
    )
    op.create_index("ix_" + name + "_project_id", name, ["project_id"])


def text(names):
    return [sa.Column(n, sa.String, nullable=False) for n in names.split()]


def upgrade():
    scoped(
        "failure_cases",
        [
            *text("result_id state hypothesis verified_cause verification created_at"),
            sa.Column("regression_case_id", sa.String),
            sa.Column("original", sa.JSON, nullable=False),
        ],
        [("result_id", "case_results"), ("regression_case_id", "test_cases")],
        ["result_id"],
    )
    scoped(
        "regressions",
        text("failure_id run_id client_key signature created_at"),
        [("failure_id", "failure_cases"), ("run_id", "runs")],
        ["failure_id", "client_key"],
    )


def downgrade():
    op.drop_table("regressions")
    op.drop_table("failure_cases")
