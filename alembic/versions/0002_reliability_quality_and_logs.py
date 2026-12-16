"""Add reliability, quality rules, raw_data, and execution logs

Revision ID: 0002_reliability_quality
Revises: 0001_initial
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_reliability_quality"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("crawl_sources", sa.Column("extraction_mode", sa.String(length=32), nullable=False, server_default="listing"))
    op.add_column("crawl_sources", sa.Column("schedule_preset", sa.String(length=32), nullable=False, server_default="custom"))
    op.add_column("crawl_sources", sa.Column("is_paused", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("crawl_sources", sa.Column("allow_concurrent_runs", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("crawl_sources", sa.Column("quality_rules", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.add_column("crawl_sources", sa.Column("layout_broken", sa.Boolean(), nullable=False, server_default=sa.text("false")))

    op.add_column("crawl_runs", sa.Column("current_url", sa.String(length=2048), nullable=True))
    op.add_column("crawl_runs", sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("crawl_runs", sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("crawl_runs", sa.Column("execution_logs", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))

    op.add_column("crawled_items", sa.Column("source_page_url", sa.String(length=2048), nullable=True))
    op.add_column("crawled_items", sa.Column("image_url", sa.String(length=2048), nullable=True))
    op.add_column("crawled_items", sa.Column("availability", sa.String(length=64), nullable=True))
    op.add_column("crawled_items", sa.Column("raw_data", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

    op.add_column("change_events", sa.Column("source_url", sa.String(length=2048), nullable=True))


def downgrade() -> None:
    op.drop_column("change_events", "source_url")
    op.drop_column("crawled_items", "raw_data")
    op.drop_column("crawled_items", "availability")
    op.drop_column("crawled_items", "image_url")
    op.drop_column("crawled_items", "source_page_url")
    op.drop_column("crawl_runs", "execution_logs")
    op.drop_column("crawl_runs", "error_count")
    op.drop_column("crawl_runs", "cancel_requested")
    op.drop_column("crawl_runs", "current_url")
    op.drop_column("crawl_sources", "layout_broken")
    op.drop_column("crawl_sources", "quality_rules")
    op.drop_column("crawl_sources", "allow_concurrent_runs")
    op.drop_column("crawl_sources", "is_paused")
    op.drop_column("crawl_sources", "schedule_preset")
    op.drop_column("crawl_sources", "extraction_mode")
