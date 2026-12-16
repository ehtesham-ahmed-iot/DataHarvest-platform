"""Initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(length=64), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=128), nullable=False, unique=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"], unique=True)

    op.create_table(
        "proxy_endpoints",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("url", sa.String(length=512), nullable=False, unique=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_healthy", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("avg_latency_ms", sa.Float(), nullable=True),
        sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "crawl_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=150), nullable=False, unique=True),
        sa.Column("base_url", sa.String(length=1024), nullable=False),
        sa.Column("start_urls", sa.JSON(), nullable=False),
        sa.Column("engine", sa.String(length=32), nullable=False, server_default="static"),
        sa.Column("item_selector", sa.String(length=256), nullable=False),
        sa.Column("field_selectors", sa.JSON(), nullable=False),
        sa.Column("pagination_selector", sa.String(length=256), nullable=True),
        sa.Column("max_pages", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("schedule_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("throttle_seconds", sa.Float(), nullable=False, server_default="2.0"),
        sa.Column("respect_robots_txt", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_dom_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_crawl_sources_name", "crawl_sources", ["name"], unique=True)
    op.create_index("ix_crawl_sources_next_run_at", "crawl_sources", ["next_run_at"])

    op.create_table(
        "crawl_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("crawl_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("proxy_id", sa.Integer(), sa.ForeignKey("proxy_endpoints.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("pages_crawled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_extracted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_valid", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_deduplicated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("anomalies_detected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("changes_detected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bytes_downloaded", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("dom_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("layout_drift_detected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_crawl_runs_source_id", "crawl_runs", ["source_id"])
    op.create_index("ix_crawl_runs_status", "crawl_runs", ["status"])

    op.create_table(
        "crawled_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("crawl_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("crawl_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_key", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("price_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("raw_price", sa.String(length=64), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("extra_data", sa.JSON(), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("validation_errors", sa.JSON(), nullable=True),
        sa.Column("is_duplicate", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("duplicate_of_id", sa.Integer(), nullable=True),
        sa.Column("is_anomaly", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("anomaly_reason", sa.String(length=256), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_crawled_items_run_id", "crawled_items", ["run_id"])
    op.create_index("ix_crawled_items_source_id", "crawled_items", ["source_id"])
    op.create_index("ix_crawled_items_item_key", "crawled_items", ["item_key"])
    op.create_index("ix_crawled_items_content_hash", "crawled_items", ["content_hash"])
    op.create_index("ix_crawled_items_source_key", "crawled_items", ["source_id", "item_key"])
    op.create_index("ix_crawled_items_run_valid", "crawled_items", ["run_id", "is_valid", "is_duplicate"])

    op.create_table(
        "change_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("crawl_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("crawl_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_run_id", sa.Integer(), sa.ForeignKey("crawl_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("item_key", sa.String(length=128), nullable=False),
        sa.Column("change_type", sa.String(length=32), nullable=False),
        sa.Column("field_name", sa.String(length=64), nullable=True),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("price_delta", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_pct_change", sa.Float(), nullable=True),
        sa.Column("similarity_score", sa.Float(), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_change_events_source_id", "change_events", ["source_id"])
    op.create_index("ix_change_events_run_id", "change_events", ["run_id"])
    op.create_index("ix_change_events_item_key", "change_events", ["item_key"])
    op.create_index("ix_change_events_change_type", "change_events", ["change_type"])
    op.create_index("ix_change_events_source_detected", "change_events", ["source_id", "detected_at"])


def downgrade() -> None:
    op.drop_table("change_events")
    op.drop_table("crawled_items")
    op.drop_table("crawl_runs")
    op.drop_table("crawl_sources")
    op.drop_table("proxy_endpoints")
    op.drop_table("api_keys")
    op.drop_table("users")
