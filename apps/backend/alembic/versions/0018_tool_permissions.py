"""Revocable workspace-scoped tool permissions (1.2.7).

Additive: one new table, no existing column changes. A 1.2.6 database upgrades in place, keeps every
task, run and message, and simply has no saved permissions (the default is "ask every time").
"""

import sqlalchemy as sa

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tool_permissions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workspace", sa.String(length=500), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("capability", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("constraints", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_tool_permissions_owner", "tool_permissions", ["user_id", "workspace"])
    op.create_index("ix_tool_permissions_tool", "tool_permissions", ["user_id", "tool_name"])


def downgrade():
    op.drop_index("ix_tool_permissions_tool", table_name="tool_permissions")
    op.drop_index("ix_tool_permissions_owner", table_name="tool_permissions")
    op.drop_table("tool_permissions")
