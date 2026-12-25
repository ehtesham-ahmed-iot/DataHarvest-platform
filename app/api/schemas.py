from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    username: str
    password: str


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    key_prefix: str
    is_active: bool
    last_used_at: datetime | None
    created_at: datetime


class ApiKeyCreated(ApiKeyRead):
    plaintext_key: str


class AnalyzeWebsiteRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=2048)
    custom_item_selector: str | None = None
    custom_field_selectors: dict[str, list[str]] | None = None
    custom_pagination_selector: str | None = None
    force_engine: Literal["static", "playwright"] | None = None


class AnalyzeWebsiteResponse(BaseModel):
    url: str
    final_url: str
    status_code: int | None
    robots_allowed: bool
    recommended_engine: str
    extraction_mode: str
    suggested_item_selector: str
    suggested_field_selectors: dict[str, list[str]]
    suggested_pagination_selector: str | None
    detected_fields: list[str]
    preview_items: list[dict[str, Any]]
    json_ld_count: int
    meta_tags_found: dict[str, str]
    restricted_reason: str | None = None
    notes: list[str] = Field(default_factory=list)


class CrawlSourceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    base_url: str = Field(..., min_length=8, max_length=1024)
    start_urls: list[str] = Field(default_factory=list)
    engine: Literal["static", "playwright"] = "static"
    extraction_mode: Literal["listing", "single_page"] = "listing"
    item_selector: str = Field(..., min_length=1, max_length=256)
    field_selectors: dict[str, list[str]]
    pagination_selector: str | None = None
    max_pages: int = Field(default=3, ge=1, le=50)
    schedule_preset: Literal["manual", "hourly", "daily", "weekly", "cron", "custom"] = "custom"
    schedule_minutes: int = Field(default=60, ge=0, le=10080)
    cron_expression: str | None = Field(default=None, max_length=128)
    throttle_seconds: float = Field(default=2.0, ge=0.0, le=60.0)
    respect_robots_txt: bool = True
    is_active: bool = True
    is_paused: bool = False
    allow_concurrent_runs: bool = False
    quality_rules: dict[str, Any] = Field(default_factory=dict)


class CrawlSourceUpdate(BaseModel):
    base_url: str | None = None
    start_urls: list[str] | None = None
    engine: Literal["static", "playwright"] | None = None
    extraction_mode: Literal["listing", "single_page"] | None = None
    item_selector: str | None = None
    field_selectors: dict[str, list[str]] | None = None
    pagination_selector: str | None = None
    max_pages: int | None = Field(default=None, ge=1, le=50)
    schedule_preset: Literal["manual", "hourly", "daily", "weekly", "cron", "custom"] | None = None
    schedule_minutes: int | None = Field(default=None, ge=0, le=10080)
    cron_expression: str | None = Field(default=None, max_length=128)
    throttle_seconds: float | None = Field(default=None, ge=0.0, le=60.0)
    respect_robots_txt: bool | None = None
    is_active: bool | None = None
    is_paused: bool | None = None
    allow_concurrent_runs: bool | None = None
    quality_rules: dict[str, Any] | None = None


class CrawlSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    base_url: str
    start_urls: list[str]
    engine: str
    extraction_mode: str
    item_selector: str
    field_selectors: dict[str, list[str]]
    pagination_selector: str | None
    max_pages: int
    schedule_preset: str
    schedule_minutes: int
    cron_expression: str | None
    throttle_seconds: float
    respect_robots_txt: bool
    is_active: bool
    is_paused: bool
    allow_concurrent_runs: bool
    quality_rules: dict[str, Any]
    layout_broken: bool
    last_dom_fingerprint: str | None
    next_run_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CrawlRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    source_name: str | None = None
    proxy_id: int | None
    status: str
    current_url: str | None
    cancel_requested: bool
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    pages_crawled: int
    items_extracted: int
    items_valid: int
    items_deduplicated: int
    anomalies_detected: int
    changes_detected: int
    error_count: int
    bytes_downloaded: int
    dom_fingerprint: str | None
    layout_drift_detected: bool
    execution_logs: list[dict[str, Any]] = Field(default_factory=list)
    error_message: str | None
    created_at: datetime


class CrawledItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    source_id: int
    item_key: str
    title: str
    url: str | None
    source_page_url: str | None
    image_url: str | None
    availability: str | None
    price_amount: Decimal | None
    currency: str | None
    raw_price: str | None
    description: str | None
    raw_data: dict[str, Any]
    extra_data: dict[str, Any]
    is_valid: bool
    validation_errors: list[str] | None
    is_duplicate: bool
    is_anomaly: bool
    anomaly_reason: str | None
    extracted_at: datetime


class ChangeEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    run_id: int
    previous_run_id: int | None
    item_key: str
    source_url: str | None
    change_type: str
    field_name: str | None
    old_value: str | None
    new_value: str | None
    price_delta: Decimal | None
    price_pct_change: float | None
    similarity_score: float | None
    detected_at: datetime


class PaginatedItemsResponse(BaseModel):
    items: list[CrawledItemRead]
    total: int
    page: int
    page_size: int
    pages: int


class PaginatedChangesResponse(BaseModel):
    items: list[ChangeEventRead]
    total: int
    page: int
    page_size: int
    pages: int


class PaginatedRunsResponse(BaseModel):
    items: list[CrawlRunRead]
    total: int
    page: int
    page_size: int
    pages: int


class ProxyCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=100)
    url: str = Field(..., min_length=7, max_length=512)
    is_active: bool = True


class ProxyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    url: str
    is_active: bool
    is_healthy: bool
    avg_latency_ms: float | None
    success_count: int
    failure_count: int
    last_checked_at: datetime | None
    last_error: str | None
    created_at: datetime


class MonitoringOverview(BaseModel):
    total_sources: int
    active_sources: int
    running_jobs: int
    total_runs: int
    completed_runs: int
    failed_runs: int
    success_rate_pct: float
    total_items: int
    valid_items: int
    invalid_items: int
    duplicate_items: int
    anomalies_detected: int
    total_changes: int
    total_bytes_downloaded: int
    total_bandwidth_mb: float
    healthy_proxies: int
    total_proxies: int


class TaskExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    task_name: str
    depends_on: list[str]
    status: str
    attempt: int
    max_retries: int
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    error_message: str | None
    output_summary: dict[str, Any]
    created_at: datetime


class QualitySummary(BaseModel):
    total_records: int
    valid_records: int
    invalid_records: int
    duplicate_records: int
    anomalous_records: int
    valid_rate_pct: float
    sources_with_broken_layout: int
