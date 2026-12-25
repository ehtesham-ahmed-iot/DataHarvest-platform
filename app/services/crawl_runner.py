import asyncio
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.crawler.engine import CrawlEngine, CrawlSessionResult, CrawlSourceConfig
from app.db.models import ChangeEvent, CrawlRun, CrawlSource, CrawledItem, ProxyEndpoint
from app.quality.anomaly import detect_anomalies
from app.quality.change_detection import detect_run_changes
from app.quality.deduplication import deduplicate_items
from app.quality.enrichment import enrich_raw_item
from app.workers.orchestrator import DAGExecutor, TaskNode, compute_next_run_at


def _pick_healthy_proxy(db: Session) -> ProxyEndpoint | None:
    return db.scalar(
        select(ProxyEndpoint)
        .where(ProxyEndpoint.is_active.is_(True), ProxyEndpoint.is_healthy.is_(True))
        .order_by(ProxyEndpoint.avg_latency_ms.asc().nulls_last(), ProxyEndpoint.id.asc())
        .limit(1)
    )


def execute_crawl_run(db: Session, source_id: int, run_id: int | None = None) -> CrawlRun:
    settings = get_settings()
    source = db.get(CrawlSource, source_id)
    if source is None:
        raise ValueError(f"CrawlSource {source_id} not found")

    if run_id is not None:
        run = db.get(CrawlRun, run_id)
        if run is None:
            raise ValueError(f"CrawlRun {run_id} not found")
    else:
        run = CrawlRun(source_id=source.id, status="queued")
        db.add(run)
        db.commit()
        db.refresh(run)

    if run.cancel_requested:
        run.status = "cancelled"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(run)
        return run

    proxy = _pick_healthy_proxy(db)
    run.proxy_id = proxy.id if proxy else None
    run.status = "running"
    run.started_at = datetime.now(timezone.utc)
    run.execution_logs = [
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": "INFO",
            "message": f"Starting DAG workflow ({source.engine}) for {source.name}",
        }
    ]
    db.commit()

    start_mono = time.monotonic()
    try:
        previous_run = db.scalar(
            select(CrawlRun)
            .where(
                CrawlRun.source_id == source.id,
                CrawlRun.status == "completed",
                CrawlRun.id != run.id,
            )
            .order_by(CrawlRun.id.desc())
            .limit(1)
        )
        previous_items: list[CrawledItem] = []
        historical_prices: dict[str, Decimal] = {}
        if previous_run is not None:
            previous_items = list(
                db.scalars(
                    select(CrawledItem).where(
                        CrawledItem.run_id == previous_run.id,
                        CrawledItem.is_valid.is_(True),
                        CrawledItem.is_duplicate.is_(False),
                    )
                ).all()
            )
            for prev in previous_items:
                if prev.price_amount is not None:
                    historical_prices[prev.item_key] = prev.price_amount

        quality_rules = source.quality_rules or {}
        req_fields = quality_rules.get("required_fields") or ["title"]
        dedup_thresh = float(
            quality_rules.get("dedup_similarity_threshold", settings.dedup_similarity_threshold)
        )
        anom_thresh = float(
            quality_rules.get("price_anomaly_pct_threshold", settings.price_anomaly_pct_threshold)
        )

        def _on_progress(curr_url: str, res: CrawlSessionResult) -> None:
            run.current_url = curr_url
            run.pages_crawled = res.pages_crawled
            run.bytes_downloaded = res.bytes_downloaded
            run.items_extracted = len(res.raw_items)
            run.error_count = len(res.errors)
            run.execution_logs = res.logs[-100:]
            db.commit()

        def _should_cancel() -> bool:
            db.refresh(run)
            return bool(run.cancel_requested)

        # ---- DAG Task Functions ----
        def task_fetch_and_extract(ctx: dict[str, Any]) -> dict[str, Any]:
            engine = CrawlEngine()
            cfg = CrawlSourceConfig(
                base_url=source.base_url,
                start_urls=source.start_urls or [source.base_url],
                engine=source.engine,
                extraction_mode=source.extraction_mode,
                item_selector=source.item_selector,
                field_selectors=source.field_selectors,
                pagination_selector=source.pagination_selector,
                max_pages=source.max_pages,
                throttle_seconds=source.throttle_seconds,
                respect_robots_txt=source.respect_robots_txt,
            )
            session_res = asyncio.run(
                engine.run(
                    cfg,
                    proxy_url=proxy.url if proxy else None,
                    on_progress=_on_progress,
                    should_cancel=_should_cancel,
                )
            )
            ctx["session_res"] = session_res
            return {
                "pages_crawled": session_res.pages_crawled,
                "raw_items": len(session_res.raw_items),
                "bytes_downloaded": session_res.bytes_downloaded,
                "errors": len(session_res.errors),
                "blocked": len(session_res.blocked_urls),
            }

        def task_validate_and_enrich(ctx: dict[str, Any]) -> dict[str, Any]:
            session_res: CrawlSessionResult = ctx["session_res"]
            enriched = [enrich_raw_item(raw, required_fields=req_fields) for raw in session_res.raw_items]
            ctx["enriched"] = enriched
            valid_count = sum(1 for it in enriched if it.is_valid)
            return {"total": len(enriched), "valid": valid_count, "invalid": len(enriched) - valid_count}

        def task_deduplicate(ctx: dict[str, Any]) -> dict[str, Any]:
            enriched = ctx["enriched"]
            dup_count = deduplicate_items(enriched, similarity_threshold=dedup_thresh)
            ctx["dup_count"] = dup_count
            return {"duplicates": dup_count}

        def task_detect_anomalies(ctx: dict[str, Any]) -> dict[str, Any]:
            enriched = ctx["enriched"]
            anomaly_count = detect_anomalies(
                enriched,
                historical_prices=historical_prices,
                pct_threshold=anom_thresh,
            )
            ctx["anomaly_count"] = anomaly_count
            return {"anomalies": anomaly_count}

        def task_detect_changes(ctx: dict[str, Any]) -> dict[str, Any]:
            session_res: CrawlSessionResult = ctx["session_res"]
            enriched = ctx["enriched"]

            if session_res.cancelled:
                final_status = "cancelled"
            elif session_res.pages_crawled == 0 and session_res.blocked_urls:
                final_status = "blocked"
            elif session_res.pages_crawled == 0 and session_res.errors:
                final_status = "failed"
            elif session_res.errors or session_res.blocked_urls:
                final_status = "partially_completed"
            else:
                final_status = "completed"

            ctx["final_status"] = final_status
            is_partial_or_failed = final_status != "completed"
            detected_changes = []
            if final_status in {"completed", "partially_completed"}:
                detected_changes = detect_run_changes(
                    current_items=enriched,
                    previous_items=previous_items,
                    current_fingerprint=session_res.dom_fingerprint,
                    previous_fingerprint=source.last_dom_fingerprint,
                    is_partial_or_failed=is_partial_or_failed,
                    source_base_url=source.base_url,
                )
            ctx["detected_changes"] = detected_changes
            return {"status": final_status, "changes": len(detected_changes)}

        def task_persist_results(ctx: dict[str, Any]) -> dict[str, Any]:
            session_res: CrawlSessionResult = ctx["session_res"]
            enriched = ctx["enriched"]
            dup_count: int = ctx["dup_count"]
            anomaly_count: int = ctx["anomaly_count"]
            final_status: str = ctx["final_status"]
            detected_changes = ctx["detected_changes"]

            db_items: list[CrawledItem] = []
            for item in enriched:
                db_item = CrawledItem(
                    run_id=run.id,
                    source_id=source.id,
                    item_key=item.item_key,
                    content_hash=item.content_hash,
                    title=item.title,
                    url=item.url,
                    source_page_url=item.source_page_url,
                    image_url=item.image_url,
                    availability=item.availability,
                    price_amount=item.price_amount,
                    currency=item.currency,
                    raw_price=item.raw_price,
                    description=item.description,
                    raw_data=item.raw_data,
                    extra_data=item.extra_data,
                    is_valid=item.is_valid,
                    validation_errors=item.validation_errors or None,
                    is_duplicate=item.is_duplicate,
                    is_anomaly=item.is_anomaly,
                    anomaly_reason=item.anomaly_reason,
                )
                db.add(db_item)
                db_items.append(db_item)
            db.flush()

            for idx, item in enumerate(enriched):
                if item.is_duplicate and item.duplicate_of_index is not None:
                    db_items[idx].duplicate_of_id = db_items[item.duplicate_of_index].id

            layout_drift = any(c.change_type == "layout_drift" for c in detected_changes)
            if session_res.pages_crawled > 0 and len(enriched) == 0 and previous_items:
                source.layout_broken = True
            elif len(enriched) > 0:
                source.layout_broken = False

            for change in detected_changes:
                db.add(
                    ChangeEvent(
                        source_id=source.id,
                        run_id=run.id,
                        previous_run_id=previous_run.id if previous_run else None,
                        item_key=change.item_key,
                        source_url=change.source_url,
                        change_type=change.change_type,
                        field_name=change.field_name,
                        old_value=change.old_value,
                        new_value=change.new_value,
                        price_delta=change.price_delta,
                        price_pct_change=change.price_pct_change,
                        similarity_score=change.similarity_score,
                    )
                )

            now = datetime.now(timezone.utc)
            run.status = final_status
            run.current_url = None
            run.finished_at = now
            run.duration_ms = int((time.monotonic() - start_mono) * 1000)
            run.pages_crawled = session_res.pages_crawled
            run.bytes_downloaded = session_res.bytes_downloaded
            run.items_extracted = len(enriched)
            run.items_valid = sum(1 for it in enriched if it.is_valid and not it.is_duplicate)
            run.items_deduplicated = dup_count
            run.anomalies_detected = anomaly_count
            run.changes_detected = len(detected_changes)
            run.error_count = len(session_res.errors)
            run.dom_fingerprint = session_res.dom_fingerprint
            run.layout_drift_detected = layout_drift
            run.execution_logs = session_res.logs[-100:]

            notes = []
            if session_res.blocked_urls:
                notes.append(f"Blocked: {len(session_res.blocked_urls)} URL(s)")
            if session_res.errors:
                notes.append("; ".join(session_res.errors[:3]))
            run.error_message = " | ".join(notes) if notes else None

            if session_res.dom_fingerprint:
                source.last_dom_fingerprint = session_res.dom_fingerprint
            source.next_run_at = compute_next_run_at(
                schedule_preset=source.schedule_preset,
                schedule_minutes=source.schedule_minutes,
                cron_expression=source.cron_expression,
                base_time=now,
            )

            if proxy is not None and final_status in {"completed", "partially_completed"}:
                proxy.success_count += 1

            db.commit()
            return {"items_saved": len(db_items), "changes_saved": len(detected_changes)}

        dag_nodes = [
            TaskNode(name="fetch_and_extract", fn=task_fetch_and_extract, depends_on=[], max_retries=1),
            TaskNode(name="validate_and_enrich", fn=task_validate_and_enrich, depends_on=["fetch_and_extract"], max_retries=1),
            TaskNode(name="deduplicate", fn=task_deduplicate, depends_on=["validate_and_enrich"], max_retries=1),
            TaskNode(name="detect_anomalies", fn=task_detect_anomalies, depends_on=["deduplicate"], max_retries=1),
            TaskNode(name="detect_changes", fn=task_detect_changes, depends_on=["deduplicate", "detect_anomalies"], max_retries=1),
            TaskNode(name="persist_results", fn=task_persist_results, depends_on=["detect_changes"], max_retries=1),
        ]

        executor = DAGExecutor(db=db, run_id=run.id, nodes=dag_nodes)
        statuses = executor.execute({})
        if any(st == "failed" for st in statuses.values()):
            failed_tasks = [name for name, st in statuses.items() if st == "failed"]
            run.status = "failed"
            run.current_url = None
            run.finished_at = datetime.now(timezone.utc)
            run.duration_ms = int((time.monotonic() - start_mono) * 1000)
            run.error_message = f"DAG task(s) failed: {', '.join(failed_tasks)}"
            db.commit()

        db.refresh(run)
        return run

    except Exception as exc:
        db.rollback()
        run = db.get(CrawlRun, run.id)
        if run is not None:
            run.status = "failed"
            run.current_url = None
            run.finished_at = datetime.now(timezone.utc)
            run.duration_ms = int((time.monotonic() - start_mono) * 1000)
            run.error_count = (run.error_count or 0) + 1
            run.error_message = str(exc)[:2000]
            logs = list(run.execution_logs or [])
            logs.append({"timestamp": datetime.now(timezone.utc).isoformat(), "level": "ERROR", "message": str(exc)})
            run.execution_logs = logs[-100:]
        if proxy is not None:
            p = db.get(ProxyEndpoint, proxy.id)
            if p is not None:
                p.failure_count += 1
                p.last_error = str(exc)[:500]
        src = db.get(CrawlSource, source_id)
        if src is not None:
            src.next_run_at = compute_next_run_at(
                schedule_preset=src.schedule_preset,
                schedule_minutes=src.schedule_minutes,
                cron_expression=src.cron_expression,
                base_time=datetime.now(timezone.utc),
            )
        db.commit()
        if run is not None:
            db.refresh(run)
        return run
