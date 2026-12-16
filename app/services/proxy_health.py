import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ProxyEndpoint


def check_proxy_endpoint(proxy: ProxyEndpoint, probe_url: str = "https://httpbin.org/ip") -> None:
    start = time.monotonic()
    try:
        with httpx.Client(proxy=proxy.url, timeout=8.0) as client:
            resp = client.get(probe_url)
            resp.raise_for_status()
        latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        proxy.is_healthy = True
        proxy.avg_latency_ms = (
            latency_ms
            if proxy.avg_latency_ms is None
            else round((proxy.avg_latency_ms * 0.7) + (latency_ms * 0.3), 2)
        )
        proxy.success_count += 1
        proxy.last_error = None
    except Exception as exc:
        proxy.is_healthy = False
        proxy.failure_count += 1
        proxy.last_error = str(exc)[:500]
    finally:
        proxy.last_checked_at = datetime.now(timezone.utc)


def check_all_proxies(db: Session) -> int:
    proxies = list(db.scalars(select(ProxyEndpoint).where(ProxyEndpoint.is_active.is_(True))).all())
    for proxy in proxies:
        check_proxy_endpoint(proxy)
    db.commit()
    return len(proxies)
