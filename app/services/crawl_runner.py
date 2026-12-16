import asyncio
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.crawler.engine import CrawlEngine, CrawlSourceConfig
from app.db.models import ChangeEvent, CrawlRun, CrawlSource, CrawledItem, ProxyEndpoint
from app.quality.anomaly import detect_anomalies
from app.quality.change_detection import detect_run_changes
from app.quality.deduplication import deduplicate_items
from app.quality.enrichment import enrich_raw_item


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

    proxy = _pick_healthy_proxy(db)
    run.proxy_id = proxy.id if proxy else None
    run.status = "running"
    run.started_at = datetime.now(timezone.utc)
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

        engine = CrawlEngine()
        cfg = CrawlSourceConfig(
            base_url=source.base_url,
            start_urls=source.start_urls or [source.base_url],
            engine=source.engine,
            item_selector=source.item_selector,
            field_selectors=source.field_selectors,
            pagination_selector=source.pagination_selector,
            max_pages=source.max_pages,
            throttle_seconds=source.throttle_seconds,
            respect_robots_txt=source.respect_robots_txt,
        )
        session_res = asyncio.run(engine.run(cfg, proxy_url=proxy.url if proxy else None))

        if session_res.pages_crawled == 0 and session_res.errors:
            raise RuntimeError("; ".join(session_res.errors))

        enriched = [enrich_raw_item(raw) for raw in session_res.raw_items]
        dup_count = deduplicate_items(enriched, similarity_threshold=settings.dedup_similarity_threshold)
        anomaly_count = detect_anomalies(
            enriched,
            historical_prices=historical_prices,
            pct_threshold=settings.price_anomaly_pct_threshold,
        )

        db_items: list[CrawledItem] = []
        for item in enriched:
            db_item = CrawledItem(
                run_id=run.id,
                source_id=source.id,
                item_key=item.item_key,
                content_hash=item.content_hash,
                title=item.title,
                url=item.url,
                price_amount=item.price_amount,
                currency=item.currency,
                raw_price=item.raw_price,
                description=item.description,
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

        # Link duplicate_of_id to actual DB primary keys
        for idx, item in enumerate(enriched):
            if item.is_duplicate and item.duplicate_of_index is not None:
                db_items[idx].duplicate_of_id = db_items[item.duplicate_of_index].id

        detected_changes = detect_run_changes(
            current_items=db_items,
            previous_items=previous_items,
            current_fingerprint=session_res.dom_fingerprint,
            previous_fingerprint=source.last_dom_fingerprint,
        )
        layout_drift = any(c.change_type == "layout_drift" for c in detected_changes)

        for change in detected_changes:
            db.add(
                ChangeEvent(
                    source_id=source.id,
                    run_id=run.id,
                    previous_run_id=previous_run.id if previous_run else None,
                    item_key=change.item_key,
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
        run.status = "completed"
        run.finished_at = now
        run.duration_ms = int((time.monotonic() - start_mono) * 1000)
        run.pages_crawled = session_res.pages_crawled
        run.bytes_downloaded = session_res.bytes_downloaded
        run.items_extracted = len(enriched)
        run.items_valid = sum(1 for it in enriched if it.is_valid and not it.is_duplicate)
        run.items_deduplicated = dup_count
        run.anomalies_detected = anomaly_count
        run.changes_detected = len(detected_changes)
        run.dom_fingerprint = session_res.dom_fingerprint
        run.layout_drift_detected = layout_drift
        if session_res.errors or session_res.blocked_urls:
            notes = []
            if session_res.blocked_urls:
                notes.append(f"Blocked by robots.txt: {len(session_res.blocked_urls)} URL(s)")
            if session_res.errors:
                notes.append("; ".join(session_res.errors[:3]))
            run.error_message = " | ".join(notes)

        if session_res.dom_fingerprint:
            source.last_dom_fingerprint = session_res.dom_fingerprint
        if source.schedule_minutes > 0:
            source.next_run_at = now + timedelta(minutes=source.schedule_minutes)

        if proxy is not None:
            proxy.success_count += 1

        db.commit()
        db.refresh(run)
        return run

    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(timezone.utc)
        run.duration_ms = int((time.monotonic() - start_mono) * 1000)
        run.error_message = str(exc)[:2000]
        if proxy is not None:
            proxy.failure_count += 1
            proxy.last_error = str(exc)[:500]
        if source.schedule_minutes > 0:
            source.next_run_at = datetime.now(timezone.utc) + timedelta(minutes=source.schedule_minutes)
        db.commit()
        db.refresh(run)
        return run
