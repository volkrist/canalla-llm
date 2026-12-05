"""Unlimited task budgets and category-scoped saved permissions (1.2.7).

Two changes, both additive in meaning:

* the task's call/file/time budgets become nullable. `NULL` means the owner chose "no fixed
  limit": the executor has nothing to compare with and must not invent a ceiling. Existing rows
  keep their numbers, so a 1.2.6 task still behaves exactly as it did.
* `tool_permissions.kind` separates an exact-tool rule from a category rule
  (`tool_name = '*'`), which is what lets one approval cover ordinary commands in a workspace
  instead of one click per invocation.
"""

import sqlalchemy as sa

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("local_tasks") as batch:
        batch.alter_column("tool_budget", existing_type=sa.Integer(), nullable=True, server_default=None)
        batch.alter_column("runtime_budget", existing_type=sa.Integer(), nullable=True, server_default=None)
        batch.alter_column(
            "file_change_budget", existing_type=sa.Integer(), nullable=True, server_default=None
        )
        batch.alter_column(
            "time_budget_seconds", existing_type=sa.Integer(), nullable=True, server_default=None
        )
    with op.batch_alter_table("tool_permissions") as batch:
        batch.add_column(sa.Column("kind", sa.String(length=16), nullable=False, server_default="tool"))


def downgrade():
    # A NULL budget cannot be represented by the old NOT NULL columns. The documented default is
    # written back on purpose: a downgrade restores a bounded executor, it never keeps "unlimited"
    # in a schema that cannot express it.
    op.execute("update local_tasks set tool_budget = 40 where tool_budget is null")
    op.execute("update local_tasks set runtime_budget = 1800 where runtime_budget is null")
    op.execute("update local_tasks set file_change_budget = 20 where file_change_budget is null")
    op.execute("update local_tasks set time_budget_seconds = 1800 where time_budget_seconds is null")
    with op.batch_alter_table("local_tasks") as batch:
        batch.alter_column(
            "tool_budget",
            existing_type=sa.Integer(),
            nullable=False,
            server_default="40",
        )
        batch.alter_column(
            "runtime_budget",
            existing_type=sa.Integer(),
            nullable=False,
            server_default="1800",
        )
        batch.alter_column(
            "file_change_budget",
            existing_type=sa.Integer(),
            nullable=False,
            server_default="20",
        )
        batch.alter_column(
            "time_budget_seconds",
            existing_type=sa.Integer(),
            nullable=False,
            server_default="1800",
        )
    with op.batch_alter_table("tool_permissions") as batch:
        batch.drop_column("kind")
