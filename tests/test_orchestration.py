from datetime import datetime, timezone

import pytest

from app.workers.orchestrator import (
    DAGExecutor,
    TaskNode,
    compute_next_run_at,
    topological_sort,
    validate_cron_expression,
)


def test_validate_cron_expression():
    assert validate_cron_expression(" 0 2 * * * ") == "0 2 * * *"
    assert validate_cron_expression("*/15 * * * *") == "*/15 * * * *"
    with pytest.raises(ValueError):
        validate_cron_expression("")
    with pytest.raises(ValueError):
        validate_cron_expression("not-a-cron")


def test_compute_next_run_at_cron():
    base = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
    nxt = compute_next_run_at(
        schedule_preset="cron",
        schedule_minutes=0,
        cron_expression="30 12 * * *",
        base_time=base,
    )
    assert nxt == datetime(2026, 12, 25, 12, 30, tzinfo=timezone.utc)


def test_topological_sort_order_and_cycle_detection():
    order = topological_sort(
        [
            TaskNode(name="c", fn=lambda _: {}, depends_on=["b"]),
            TaskNode(name="a", fn=lambda _: {}, depends_on=[]),
            TaskNode(name="b", fn=lambda _: {}, depends_on=["a"]),
        ]
    )
    assert [n.name for n in order] == ["a", "b", "c"]

    with pytest.raises(ValueError, match="Cycle detected"):
        topological_sort(
            [
                TaskNode(name="a", fn=lambda _: {}, depends_on=["b"]),
                TaskNode(name="b", fn=lambda _: {}, depends_on=["a"]),
            ]
        )

    with pytest.raises(ValueError, match="unknown task"):
        topological_sort([TaskNode(name="a", fn=lambda _: {}, depends_on=["missing"])])


def test_dag_executor_retries_and_downstream_skip():
    calls: dict[str, int] = {"flaky": 0, "fail": 0, "downstream": 0}

    def flaky(ctx):
        calls["flaky"] += 1
        if calls["flaky"] == 1:
            raise RuntimeError("transient error")
        ctx["ok"] = True
        return {"attempt_ok": calls["flaky"]}

    def always_fail(ctx):
        calls["fail"] += 1
        raise RuntimeError("permanent error")

    def downstream(ctx):
        calls["downstream"] += 1
        return {}

    executor = DAGExecutor(
        db=None,
        run_id=None,
        nodes=[
            TaskNode(name="flaky", fn=flaky, max_retries=2, retry_backoff_seconds=0),
            TaskNode(name="fail", fn=always_fail, depends_on=["flaky"], max_retries=1, retry_backoff_seconds=0),
            TaskNode(name="downstream", fn=downstream, depends_on=["fail"], max_retries=0),
        ],
    )
    statuses = executor.execute({})
    assert statuses == {"flaky": "success", "fail": "failed", "downstream": "skipped"}
    assert calls["flaky"] == 2
    assert calls["fail"] == 2
    assert calls["downstream"] == 0
