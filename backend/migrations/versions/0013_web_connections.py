"""Add project-scoped connection configuration without rewriting existing data."""

from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = depends_on = None


def identity():
    return [
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "project_id", sa.String(), sa.ForeignKey("projects.id"), nullable=False
        ),
        sa.UniqueConstraint("project_id", "id"),
    ]


def upgrade():
    op.create_table(
        "connection_credentials",
        *identity(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("public", sa.JSON(), nullable=False),
        sa.Column("encrypted", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    op.create_table(
        "product_connections",
        *identity(),
        sa.Column("target_id", sa.String(), nullable=False, unique=True),
        sa.Column("credential_id", sa.String()),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("verified", sa.JSON()),
        sa.Column("check_state", sa.String(), nullable=False),
        sa.Column("check_message", sa.String(), nullable=False),
        sa.Column("checked_at", sa.String()),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "target_id"], ["targets.project_id", "targets.id"]
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "credential_id"],
            ["connection_credentials.project_id", "connection_credentials.id"],
        ),
    )
    op.create_table(
        "connection_windows",
        *identity(),
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("starts_at", sa.String(), nullable=False),
        sa.Column("ends_at", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("approval_reference", sa.String(), nullable=False),
        sa.Column("approved_at", sa.String()),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("dispatches", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "connection_id"],
            ["product_connections.project_id", "product_connections.id"],
        ),
    )
    for table in (
        "connection_credentials",
        "product_connections",
        "connection_windows",
    ):
        op.create_index("ix_" + table + "_project_id", table, ["project_id"])


def downgrade():
    # Never discard newly authored connections or approvals as a side effect of rollback.
    bind = op.get_bind()
    for table in (
        "connection_windows",
        "product_connections",
        "connection_credentials",
    ):
        if bind.execute(sa.text("SELECT count(*) FROM " + table)).scalar():
            raise RuntimeError(
                "Connection data exists: retain it and restore a verified backup after explicit review"
            )
    for table in (
        "connection_windows",
        "product_connections",
        "connection_credentials",
    ):
        op.drop_table(table)
