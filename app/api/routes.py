import csv
import io
import json
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.api.deps import require_auth
from app.api.schemas import (
    AnalyzeWebsiteRequest,
    AnalyzeWebsiteResponse,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRead,
    ChangeEventRead,
    CrawlRunRead,
    CrawlSourceCreate,
    CrawlSourceRead,
    CrawlSourceUpdate,
    CrawledItemRead,
    LoginRequest,
    MonitoringOverview,
    PaginatedChangesResponse,
    PaginatedItemsResponse,
    PaginatedRunsResponse,
    ProxyCreate,
    ProxyRead,
    QualitySummary,
    TaskExecutionRead,
    TokenResponse,
)
from app.core.config import get_settings
from app.core.rate_limit import LoginRateLimiter
from app.core.security import create_access_token, generate_api_key, verify_password
from app.core.ssrf import SSRFError, mask_proxy_url, validate_public_url
from app.crawler.analyzer import analyze_website
from app.db.models import (
    ApiKey,
    ChangeEvent,
    CrawlRun,
    CrawlSource,
    CrawledItem,
    ProxyEndpoint,
    TaskExecution,
    User,
)
from app.db.session import get_db
from app.services.crawl_runner import execute_crawl_run
from app.services.proxy_health import check_proxy_endpoint
from app.workers.orchestrator import compute_next_run_at, validate_cron_expression
from app.workers.tasks import compute_schedule_minutes

router = APIRouter(prefix="/api/v1")

_login_limiter: LoginRateLimiter | None = None


def _get_login_limiter() -> LoginRateLimiter:
    global _login_limiter
    if _login_limiter is None:
        settings = get_settings()
        _login_limiter = LoginRateLimiter(
            max_attempts=settings.login_rate_limit_attempts,
            window_seconds=settings.login_rate_limit_window_seconds,
        )
    return _login_limiter


def _csv_safe(value: object) -> str:
    """Prevent spreadsheet formula injection (CWE-1236) in CSV cells."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _serialize_proxy(proxy: ProxyEndpoint) -> ProxyRead:
    data = ProxyRead.model_validate(proxy)
    data.url = mask_proxy_url(proxy.url)
    return data


@router.get("/health", tags=["system"])
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/auth/token", response_model=TokenResponse, tags=["auth"])
def login_for_access_token(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = _get_login_limiter().check_and_record(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many login attempts. Retry after {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(select(User).where(User.username == payload.username, User.is_active.is_(True)))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_access_token(subject=user.username)
    return TokenResponse(access_token=token)


# --- Website Analyzer ---
@router.post("/scraper/analyze", response_model=AnalyzeWebsiteResponse, tags=["scraper"])
async def analyze_target_website(
    payload: AnalyzeWebsiteRequest,
    _: str = Depends(require_auth),
) -> AnalyzeWebsiteResponse:
    try:
        res = await analyze_website(
            url=payload.url,
            custom_item_selector=payload.custom_item_selector,
            custom_field_selectors=payload.custom_field_selectors,
            custom_pagination_selector=payload.custom_pagination_selector,
            force_engine=payload.force_engine,
        )
    except SSRFError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AnalyzeWebsiteResponse(**res.__dict__)


# --- API Keys ---
@router.get("/api-keys", response_model=list[ApiKeyRead], tags=["auth"])
def list_api_keys(
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[ApiKey]:
    return list(db.scalars(select(ApiKey).order_by(ApiKey.id.desc())).all())


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=201, tags=["auth"])
def create_api_key(
    payload: ApiKeyCreate,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> ApiKeyCreated:
    raw, key_hash = generate_api_key()
    record = ApiKey(name=payload.name, key_prefix=raw[:10], key_hash=key_hash)
    db.add(record)
    db.commit()
    db.refresh(record)
    return ApiKeyCreated(
        id=record.id,
        name=record.name,
        key_prefix=record.key_prefix,
        is_active=record.is_active,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
        plaintext_key=raw,
    )


@router.delete("/api-keys/{key_id}", status_code=204, tags=["auth"])
def revoke_api_key(
    key_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> None:
    record = db.get(ApiKey, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="API key not found")
    record.is_active = False
    db.commit()


# --- Crawl Sources & Scheduling ---
@router.get("/sources", response_model=list[CrawlSourceRead], tags=["sources"])
def list_sources(
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[CrawlSource]:
    return list(db.scalars(select(CrawlSource).order_by(CrawlSource.id.desc())).all())


@router.post("/sources", response_model=CrawlSourceRead, status_code=201, tags=["sources"])
def create_source(
    payload: CrawlSourceCreate,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlSource:
    settings = get_settings()
    try:
        validate_public_url(payload.base_url, allow_private=not settings.enable_ssrf_protection)
        for u in payload.start_urls:
            validate_public_url(u, allow_private=not settings.enable_ssrf_protection)
    except SSRFError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = db.scalar(select(CrawlSource).where(CrawlSource.name == payload.name))
    if existing:
        raise HTTPException(status_code=409, detail="Source with this name already exists")

    cron_expr: str | None = None
    if payload.cron_expression:
        try:
            cron_expr = validate_cron_expression(payload.cron_expression)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif payload.schedule_preset == "cron":
        raise HTTPException(status_code=400, detail="cron_expression is required when schedule_preset is 'cron'")

    sched_mins = compute_schedule_minutes(payload.schedule_preset, payload.schedule_minutes)
    next_run = (
        compute_next_run_at(
            schedule_preset=payload.schedule_preset,
            schedule_minutes=sched_mins,
            cron_expression=cron_expr,
        )
        if payload.is_active and not payload.is_paused
        else None
    )
    source = CrawlSource(
        name=payload.name,
        base_url=payload.base_url,
        start_urls=payload.start_urls or [payload.base_url],
        engine=payload.engine,
        extraction_mode=payload.extraction_mode,
        item_selector=payload.item_selector,
        field_selectors=payload.field_selectors,
        pagination_selector=payload.pagination_selector,
        max_pages=payload.max_pages,
        schedule_preset=payload.schedule_preset,
        schedule_minutes=sched_mins,
        cron_expression=cron_expr,
        throttle_seconds=payload.throttle_seconds,
        respect_robots_txt=payload.respect_robots_txt,
        is_active=payload.is_active,
        is_paused=payload.is_paused,
        allow_concurrent_runs=payload.allow_concurrent_runs,
        quality_rules=payload.quality_rules,
        next_run_at=next_run,
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


@router.get("/sources/{source_id}", response_model=CrawlSourceRead, tags=["sources"])
def get_source(
    source_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlSource:
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return source


@router.patch("/sources/{source_id}", response_model=CrawlSourceRead, tags=["sources"])
def update_source(
    source_id: int,
    payload: CrawlSourceUpdate,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlSource:
    settings = get_settings()
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")

    updates = payload.model_dump(exclude_unset=True)
    if "base_url" in updates and updates["base_url"]:
        try:
            validate_public_url(updates["base_url"], allow_private=not settings.enable_ssrf_protection)
        except SSRFError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if "cron_expression" in updates and updates["cron_expression"]:
        try:
            updates["cron_expression"] = validate_cron_expression(updates["cron_expression"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    for key, value in updates.items():
        setattr(source, key, value)

    if "schedule_preset" in updates or "schedule_minutes" in updates or "cron_expression" in updates:
        source.schedule_minutes = compute_schedule_minutes(source.schedule_preset, source.schedule_minutes)
        if source.is_active and not source.is_paused:
            source.next_run_at = compute_next_run_at(
                schedule_preset=source.schedule_preset,
                schedule_minutes=source.schedule_minutes,
                cron_expression=source.cron_expression,
            )
        else:
            source.next_run_at = None

    if "item_selector" in updates or "field_selectors" in updates:
        source.layout_broken = False

    db.commit()
    db.refresh(source)
    return source


@router.post("/sources/{source_id}/pause", response_model=CrawlSourceRead, tags=["sources"])
def pause_source(
    source_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlSource:
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    source.is_paused = True
    db.commit()
    db.refresh(source)
    return source


@router.post("/sources/{source_id}/resume", response_model=CrawlSourceRead, tags=["sources"])
def resume_source(
    source_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlSource:
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    source.is_paused = False
    source.next_run_at = compute_next_run_at(
        schedule_preset=source.schedule_preset,
        schedule_minutes=source.schedule_minutes,
        cron_expression=source.cron_expression,
    )
    db.commit()
    db.refresh(source)
    return source


@router.delete("/sources/{source_id}", status_code=204, tags=["sources"])
def delete_source(
    source_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> None:
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    db.delete(source)
    db.commit()


@router.post("/sources/{source_id}/run", response_model=CrawlRunRead, status_code=202, tags=["sources"])
def trigger_crawl_run(
    source_id: int,
    inline: bool = Query(default=False, description="Run synchronously in-process instead of Celery queue"),
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlRunRead:
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")

    if not source.allow_concurrent_runs:
        active_run = db.scalar(
            select(CrawlRun).where(
                CrawlRun.source_id == source.id,
                CrawlRun.status.in_(["queued", "running"]),
            )
        )
        if active_run is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Source already has an active run (#{active_run.id}, status={active_run.status})",
            )

    run = CrawlRun(source_id=source.id, status="queued")
    db.add(run)
    db.commit()
    db.refresh(run)

    if inline:
        run = execute_crawl_run(db, source_id=source.id, run_id=run.id)
    else:
        from app.workers.tasks import run_crawl_job

        run_crawl_job.delay(source.id, run.id)

    res = CrawlRunRead.model_validate(run)
    res.source_name = source.name
    return res


# --- Runs & Live Monitor ---
@router.get("/runs/{run_id}", response_model=CrawlRunRead, tags=["monitoring"])
def get_run_status(
    run_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlRunRead:
    run = db.get(CrawlRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    source = db.get(CrawlSource, run.source_id)
    res = CrawlRunRead.model_validate(run)
    res.source_name = source.name if source else None
    return res


@router.get("/runs/{run_id}/tasks", response_model=list[TaskExecutionRead], tags=["orchestration"])
def list_run_tasks(
    run_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[TaskExecution]:
    run = db.get(CrawlRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return list(
        db.scalars(
            select(TaskExecution)
            .where(TaskExecution.run_id == run_id)
            .order_by(TaskExecution.id.asc())
        ).all()
    )


@router.post("/runs/{run_id}/cancel", response_model=CrawlRunRead, tags=["monitoring"])
def cancel_crawl_run(
    run_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> CrawlRunRead:
    run = db.get(CrawlRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status in {"completed", "failed", "blocked", "cancelled", "partially_completed"}:
        raise HTTPException(status_code=409, detail=f"Cannot cancel run in status '{run.status}'")

    run.cancel_requested = True
    if run.status == "queued":
        run.status = "cancelled"
        run.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)
    source = db.get(CrawlSource, run.source_id)
    res = CrawlRunRead.model_validate(run)
    res.source_name = source.name if source else None
    return res


# --- Items & Exports ---
def _build_items_query(
    db: Session,
    source_id: int | None,
    run_id: int | None,
    min_price: Decimal | None,
    max_price: Decimal | None,
    currency: str | None,
    is_anomaly: bool | None,
    is_valid: bool | None,
    include_duplicates: bool,
    latest_only: bool,
    search: str | None,
) -> Select[tuple[CrawledItem]]:
    stmt = select(CrawledItem)
    if latest_only:
        latest_run_subq = (
            select(func.max(CrawlRun.id))
            .where(CrawlRun.status == "completed")
            .group_by(CrawlRun.source_id)
        )
        stmt = stmt.where(CrawledItem.run_id.in_(latest_run_subq))
    if source_id is not None:
        stmt = stmt.where(CrawledItem.source_id == source_id)
    if run_id is not None:
        stmt = stmt.where(CrawledItem.run_id == run_id)
    if not include_duplicates:
        stmt = stmt.where(CrawledItem.is_duplicate.is_(False))
    if is_valid is not None:
        stmt = stmt.where(CrawledItem.is_valid.is_(is_valid))
    if min_price is not None:
        stmt = stmt.where(CrawledItem.price_amount >= min_price)
    if max_price is not None:
        stmt = stmt.where(CrawledItem.price_amount <= max_price)
    if currency:
        stmt = stmt.where(CrawledItem.currency == currency.upper())
    if is_anomaly is not None:
        stmt = stmt.where(CrawledItem.is_anomaly.is_(is_anomaly))
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            CrawledItem.title.ilike(pattern) | CrawledItem.description.ilike(pattern)
        )
    return stmt


@router.get("/items", response_model=PaginatedItemsResponse, tags=["items"])
def list_items(
    source_id: int | None = None,
    run_id: int | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    currency: str | None = None,
    is_anomaly: bool | None = None,
    is_valid: bool | None = None,
    include_duplicates: bool = False,
    latest_only: bool = False,
    search: str | None = None,
    sort_by: Literal["extracted_at", "price_amount", "title"] = "extracted_at",
    sort_dir: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> PaginatedItemsResponse:
    base_stmt = _build_items_query(
        db,
        source_id,
        run_id,
        min_price,
        max_price,
        currency,
        is_anomaly,
        is_valid,
        include_duplicates,
        latest_only,
        search,
    )
    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0

    sort_col = getattr(CrawledItem, sort_by)
    order_expr = sort_col.asc() if sort_dir == "asc" else sort_col.desc()
    rows = list(
        db.scalars(
            base_stmt.order_by(order_expr, CrawledItem.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    pages = max(1, math.ceil(total / page_size)) if total else 1
    return PaginatedItemsResponse(
        items=[CrawledItemRead.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/exports/items", tags=["exports"])
def export_items(
    format: Literal["csv", "json"] = "csv",
    source_id: int | None = None,
    run_id: int | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    currency: str | None = None,
    is_anomaly: bool | None = None,
    is_valid: bool | None = None,
    include_duplicates: bool = False,
    latest_only: bool = False,
    search: str | None = None,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stmt = _build_items_query(
        db,
        source_id,
        run_id,
        min_price,
        max_price,
        currency,
        is_anomaly,
        is_valid,
        include_duplicates,
        latest_only,
        search,
    ).order_by(CrawledItem.id.desc())
    rows = list(db.scalars(stmt).all())

    if format == "json":
        payload = [
            {
                "id": r.id,
                "run_id": r.run_id,
                "source_id": r.source_id,
                "item_key": r.item_key,
                "title": r.title,
                "url": r.url,
                "image_url": r.image_url,
                "availability": r.availability,
                "price_amount": str(r.price_amount) if r.price_amount is not None else None,
                "currency": r.currency,
                "raw_price": r.raw_price,
                "description": r.description,
                "raw_data": r.raw_data,
                "extra_data": r.extra_data,
                "is_valid": r.is_valid,
                "is_duplicate": r.is_duplicate,
                "is_anomaly": r.is_anomaly,
                "anomaly_reason": r.anomaly_reason,
                "extracted_at": r.extracted_at.isoformat(),
            }
            for r in rows
        ]
        buf = io.BytesIO(json.dumps(payload, indent=2).encode("utf-8"))
        return StreamingResponse(
            buf,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="dataharvest_items.json"'},
        )

    text_buf = io.StringIO()
    fieldnames = [
        "id",
        "run_id",
        "source_id",
        "item_key",
        "title",
        "url",
        "image_url",
        "availability",
        "price_amount",
        "currency",
        "raw_price",
        "description",
        "is_valid",
        "is_duplicate",
        "is_anomaly",
        "anomaly_reason",
        "extracted_at",
    ]
    writer = csv.DictWriter(text_buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(
            {
                "id": r.id,
                "run_id": r.run_id,
                "source_id": r.source_id,
                "item_key": _csv_safe(r.item_key),
                "title": _csv_safe(r.title),
                "url": _csv_safe(r.url),
                "image_url": _csv_safe(r.image_url),
                "availability": _csv_safe(r.availability),
                "price_amount": str(r.price_amount) if r.price_amount is not None else "",
                "currency": _csv_safe(r.currency),
                "raw_price": _csv_safe(r.raw_price),
                "description": _csv_safe(r.description),
                "is_valid": r.is_valid,
                "is_duplicate": r.is_duplicate,
                "is_anomaly": r.is_anomaly,
                "anomaly_reason": _csv_safe(r.anomaly_reason),
                "extracted_at": r.extracted_at.isoformat(),
            }
        )
    byte_buf = io.BytesIO(text_buf.getvalue().encode("utf-8"))
    return StreamingResponse(
        byte_buf,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="dataharvest_items.csv"'},
    )


@router.get("/exports/changes", tags=["exports"])
def export_changes(
    format: Literal["csv", "json"] = "csv",
    source_id: int | None = None,
    run_id: int | None = None,
    change_type: str | None = None,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    stmt = select(ChangeEvent)
    if source_id is not None:
        stmt = stmt.where(ChangeEvent.source_id == source_id)
    if run_id is not None:
        stmt = stmt.where(ChangeEvent.run_id == run_id)
    if change_type:
        stmt = stmt.where(ChangeEvent.change_type == change_type)
    rows = list(db.scalars(stmt.order_by(ChangeEvent.detected_at.desc(), ChangeEvent.id.desc())).all())

    if format == "json":
        payload = [
            {
                "id": r.id,
                "source_id": r.source_id,
                "run_id": r.run_id,
                "item_key": r.item_key,
                "source_url": r.source_url,
                "change_type": r.change_type,
                "field_name": r.field_name,
                "old_value": r.old_value,
                "new_value": r.new_value,
                "price_delta": str(r.price_delta) if r.price_delta is not None else None,
                "price_pct_change": r.price_pct_change,
                "similarity_score": r.similarity_score,
                "detected_at": r.detected_at.isoformat(),
            }
            for r in rows
        ]
        buf = io.BytesIO(json.dumps(payload, indent=2).encode("utf-8"))
        return StreamingResponse(
            buf,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="dataharvest_changes.json"'},
        )

    text_buf = io.StringIO()
    fieldnames = [
        "id",
        "source_id",
        "run_id",
        "item_key",
        "source_url",
        "change_type",
        "field_name",
        "old_value",
        "new_value",
        "price_delta",
        "price_pct_change",
        "similarity_score",
        "detected_at",
    ]
    writer = csv.DictWriter(text_buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(
            {
                "id": r.id,
                "source_id": r.source_id,
                "run_id": r.run_id,
                "item_key": _csv_safe(r.item_key),
                "source_url": _csv_safe(r.source_url),
                "change_type": _csv_safe(r.change_type),
                "field_name": _csv_safe(r.field_name),
                "old_value": _csv_safe(r.old_value),
                "new_value": _csv_safe(r.new_value),
                "price_delta": str(r.price_delta) if r.price_delta is not None else "",
                "price_pct_change": r.price_pct_change if r.price_pct_change is not None else "",
                "similarity_score": r.similarity_score if r.similarity_score is not None else "",
                "detected_at": r.detected_at.isoformat(),
            }
        )
    byte_buf = io.BytesIO(text_buf.getvalue().encode("utf-8"))
    return StreamingResponse(
        byte_buf,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="dataharvest_changes.csv"'},
    )


# --- Change Events ---
@router.get("/changes", response_model=PaginatedChangesResponse, tags=["changes"])
def list_changes(
    source_id: int | None = None,
    run_id: int | None = None,
    change_type: str | None = None,
    since: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> PaginatedChangesResponse:
    stmt = select(ChangeEvent)
    if source_id is not None:
        stmt = stmt.where(ChangeEvent.source_id == source_id)
    if run_id is not None:
        stmt = stmt.where(ChangeEvent.run_id == run_id)
    if change_type:
        stmt = stmt.where(ChangeEvent.change_type == change_type)
    if since is not None:
        stmt = stmt.where(ChangeEvent.detected_at >= since)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(ChangeEvent.detected_at.desc(), ChangeEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    pages = max(1, math.ceil(total / page_size)) if total else 1
    return PaginatedChangesResponse(
        items=[ChangeEventRead.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


# --- Quality Summary ---
@router.get("/quality/summary", response_model=QualitySummary, tags=["quality"])
def quality_summary(
    source_id: int | None = None,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> QualitySummary:
    base = select(CrawledItem)
    if source_id is not None:
        base = base.where(CrawledItem.source_id == source_id)

    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    valid = (
        db.scalar(
            select(func.count()).select_from(
                base.where(CrawledItem.is_valid.is_(True), CrawledItem.is_duplicate.is_(False)).subquery()
            )
        )
        or 0
    )
    invalid = (
        db.scalar(select(func.count()).select_from(base.where(CrawledItem.is_valid.is_(False)).subquery()))
        or 0
    )
    dups = (
        db.scalar(select(func.count()).select_from(base.where(CrawledItem.is_duplicate.is_(True)).subquery()))
        or 0
    )
    anoms = (
        db.scalar(select(func.count()).select_from(base.where(CrawledItem.is_anomaly.is_(True)).subquery()))
        or 0
    )
    broken = (
        db.scalar(select(func.count(CrawlSource.id)).where(CrawlSource.layout_broken.is_(True))) or 0
    )
    valid_rate = round((valid / total) * 100.0, 2) if total else 0.0
    return QualitySummary(
        total_records=total,
        valid_records=valid,
        invalid_records=invalid,
        duplicate_records=dups,
        anomalous_records=anoms,
        valid_rate_pct=valid_rate,
        sources_with_broken_layout=broken,
    )


# --- Proxies ---
@router.get("/proxies", response_model=list[ProxyRead], tags=["proxies"])
def list_proxies(
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[ProxyRead]:
    rows = list(db.scalars(select(ProxyEndpoint).order_by(ProxyEndpoint.id.desc())).all())
    return [_serialize_proxy(p) for p in rows]


@router.post("/proxies", response_model=ProxyRead, status_code=201, tags=["proxies"])
def create_proxy(
    payload: ProxyCreate,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> ProxyRead:
    existing = db.scalar(select(ProxyEndpoint).where(ProxyEndpoint.url == payload.url))
    if existing:
        raise HTTPException(status_code=409, detail="Proxy URL already registered")
    proxy = ProxyEndpoint(label=payload.label, url=payload.url, is_active=payload.is_active)
    db.add(proxy)
    db.commit()
    db.refresh(proxy)
    return _serialize_proxy(proxy)


@router.post("/proxies/{proxy_id}/check", response_model=ProxyRead, tags=["proxies"])
def run_proxy_health_check(
    proxy_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> ProxyRead:
    proxy = db.get(ProxyEndpoint, proxy_id)
    if proxy is None:
        raise HTTPException(status_code=404, detail="Proxy not found")
    check_proxy_endpoint(proxy)
    db.commit()
    db.refresh(proxy)
    return _serialize_proxy(proxy)


@router.delete("/proxies/{proxy_id}", status_code=204, tags=["proxies"])
def delete_proxy(
    proxy_id: int,
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> None:
    proxy = db.get(ProxyEndpoint, proxy_id)
    if proxy is None:
        raise HTTPException(status_code=404, detail="Proxy not found")
    db.delete(proxy)
    db.commit()


# --- Monitoring ---
@router.get("/monitoring/overview", response_model=MonitoringOverview, tags=["monitoring"])
def monitoring_overview(
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> MonitoringOverview:
    total_sources = db.scalar(select(func.count(CrawlSource.id))) or 0
    active_sources = (
        db.scalar(select(func.count(CrawlSource.id)).where(CrawlSource.is_active.is_(True), CrawlSource.is_paused.is_(False)))
        or 0
    )
    running_jobs = (
        db.scalar(select(func.count(CrawlRun.id)).where(CrawlRun.status.in_(["queued", "running"]))) or 0
    )
    total_runs = db.scalar(select(func.count(CrawlRun.id))) or 0
    completed_runs = (
        db.scalar(select(func.count(CrawlRun.id)).where(CrawlRun.status == "completed")) or 0
    )
    failed_runs = (
        db.scalar(select(func.count(CrawlRun.id)).where(CrawlRun.status.in_(["failed", "blocked"]))) or 0
    )
    finished_runs = (
        db.scalar(
            select(func.count(CrawlRun.id)).where(
                CrawlRun.status.in_(["completed", "partially_completed", "failed", "blocked"])
            )
        )
        or 0
    )
    success_rate_pct = round((completed_runs / finished_runs) * 100.0, 2) if finished_runs else 0.0

    total_items = db.scalar(select(func.count(CrawledItem.id))) or 0
    valid_items = (
        db.scalar(
            select(func.count(CrawledItem.id)).where(
                CrawledItem.is_valid.is_(True), CrawledItem.is_duplicate.is_(False)
            )
        )
        or 0
    )
    invalid_items = (
        db.scalar(select(func.count(CrawledItem.id)).where(CrawledItem.is_valid.is_(False))) or 0
    )
    duplicate_items = (
        db.scalar(select(func.count(CrawledItem.id)).where(CrawledItem.is_duplicate.is_(True))) or 0
    )
    anomalies_detected = (
        db.scalar(select(func.count(CrawledItem.id)).where(CrawledItem.is_anomaly.is_(True))) or 0
    )
    total_changes = db.scalar(select(func.count(ChangeEvent.id))) or 0
    total_bytes = db.scalar(select(func.coalesce(func.sum(CrawlRun.bytes_downloaded), 0))) or 0

    total_proxies = db.scalar(select(func.count(ProxyEndpoint.id))) or 0
    healthy_proxies = (
        db.scalar(
            select(func.count(ProxyEndpoint.id)).where(
                ProxyEndpoint.is_active.is_(True), ProxyEndpoint.is_healthy.is_(True)
            )
        )
        or 0
    )

    return MonitoringOverview(
        total_sources=total_sources,
        active_sources=active_sources,
        running_jobs=running_jobs,
        total_runs=total_runs,
        completed_runs=completed_runs,
        failed_runs=failed_runs,
        success_rate_pct=success_rate_pct,
        total_items=total_items,
        valid_items=valid_items,
        invalid_items=invalid_items,
        duplicate_items=duplicate_items,
        anomalies_detected=anomalies_detected,
        total_changes=total_changes,
        total_bytes_downloaded=int(total_bytes),
        total_bandwidth_mb=round(int(total_bytes) / (1024 * 1024), 3),
        healthy_proxies=healthy_proxies,
        total_proxies=total_proxies,
    )


@router.get("/monitoring/runs", response_model=PaginatedRunsResponse, tags=["monitoring"])
def monitoring_runs(
    source_id: int | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> PaginatedRunsResponse:
    stmt = select(CrawlRun, CrawlSource.name).join(CrawlSource, CrawlRun.source_id == CrawlSource.id)
    if source_id is not None:
        stmt = stmt.where(CrawlRun.source_id == source_id)
    if status_filter:
        stmt = stmt.where(CrawlRun.status == status_filter)

    count_stmt = select(CrawlRun)
    if source_id is not None:
        count_stmt = count_stmt.where(CrawlRun.source_id == source_id)
    if status_filter:
        count_stmt = count_stmt.where(CrawlRun.status == status_filter)
    total = db.scalar(select(func.count()).select_from(count_stmt.subquery())) or 0

    rows = db.execute(
        stmt.order_by(CrawlRun.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()

    items: list[CrawlRunRead] = []
    for run, source_name in rows:
        item = CrawlRunRead.model_validate(run)
        item.source_name = source_name
        items.append(item)

    pages = max(1, math.ceil(total / page_size)) if total else 1
    return PaginatedRunsResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )
