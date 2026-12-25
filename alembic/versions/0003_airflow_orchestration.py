"""Add cron_expression and task_executions DAG tracking table

Revision ID: 0003_airflow_orchestration
Revises: 0002_reliability_quality
Create Date: 2026-12-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_airflow_orchestration"
down_revision: Union[str, None] = "0002_reliability_quality"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("crawl_sources", sa.Column("cron_expression", sa.String(length=128), nullable=True))

    op.create_table(
        "task_executions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("crawl_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_name", sa.String(length=64), nullable=False),
        sa.Column("depends_on", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("output_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_task_executions_run_id", "task_executions", ["run_id"])
    op.create_index("ix_task_executions_task_name", "task_executions", ["task_name"])
    op.create_index("ix_task_executions_status", "task_executions", ["status"])
    op.create_index("ix_task_executions_run_task", "task_executions", ["run_id", "task_name"])


def downgrade() -> None:
    op.drop_table("task_executions")
    op.drop_column("crawl_sources", "cron_expression")
