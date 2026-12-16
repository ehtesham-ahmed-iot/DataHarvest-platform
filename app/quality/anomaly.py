from decimal import Decimal
from statistics import median

from app.quality.enrichment import EnrichedItem


def detect_anomalies(
    items: list[EnrichedItem],
    historical_prices: dict[str, Decimal],
    pct_threshold: float = 50.0,
) -> int:
    """
    Flag price anomalies using:
    1) Non-positive price checks
    2) Historical per-item price jump/drop threshold
    3) Cross-run IQR outlier bounds when >= 5 priced items exist
    Returns number of flagged anomalies.
    """
    anomaly_count = 0

    priced = sorted(
        float(item.price_amount)
        for item in items
        if item.is_valid and not item.is_duplicate and item.price_amount is not None
    )
    upper_iqr_bound: float | None = None
    if len(priced) >= 5:
        q1 = priced[len(priced) // 4]
        q3 = priced[(3 * len(priced)) // 4]
        iqr = q3 - q1
        if iqr > 0:
            upper_iqr_bound = q3 + 3.0 * iqr

    for item in items:
        if item.is_duplicate or not item.is_valid:
            continue

        if item.price_amount is not None:
            if item.price_amount <= 0:
                item.is_anomaly = True
                item.anomaly_reason = f"Non-positive price detected: {item.price_amount}"
                anomaly_count += 1
                continue

            prev_price = historical_prices.get(item.item_key)
            if prev_price is not None and prev_price > 0:
                pct_diff = abs(float(item.price_amount - prev_price) / float(prev_price)) * 100.0
                if pct_diff >= pct_threshold:
                    item.is_anomaly = True
                    item.anomaly_reason = (
                        f"Price shifted {pct_diff:.1f}% vs previous run "
                        f"({prev_price} -> {item.price_amount})"
                    )
                    anomaly_count += 1
                    continue

            if upper_iqr_bound is not None and float(item.price_amount) > upper_iqr_bound:
                med = median(priced)
                item.is_anomaly = True
                item.anomaly_reason = (
                    f"Statistical outlier: {item.price_amount} exceeds 3x IQR bound "
                    f"(run median={med:.2f})"
                )
                anomaly_count += 1

    return anomaly_count
