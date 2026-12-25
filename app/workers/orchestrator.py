"""Mini-Airflow DAG workflow orchestrator and cron scheduling utilities."""
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from croniter import croniter
from sqlalchemy.orm import Session

from app.db.models import TaskExecution


def validate_cron_expression(expr: str) -> str:
    """Validate a standard 5-field cron expression and return the stripped string."""
    cleaned = (expr or "").strip()
    if not cleaned:
        raise ValueError("Cron expression cannot be empty")
    if not croniter.is_valid(cleaned):
        raise ValueError(f"Invalid cron expression: '{cleaned}' (expected e.g. '0 2 * * *')")
    return cleaned


def compute_next_run_at(
    *,
    schedule_preset: str,
    schedule_minutes: int,
    cron_expression: str | None = None,
    base_time: datetime | None = None,
) -> datetime | None:
    """Compute the next UTC execution time from a cron expression or interval schedule."""
    now = base_time or datetime.now(timezone.utc)
    if cron_expression:
        validated = validate_cron_expression(cron_expression)
        nxt = croniter(validated, now).get_next(datetime)
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        return nxt
    if schedule_preset == "manual" or schedule_minutes <= 0:
        return None
    return now + timedelta(minutes=schedule_minutes)


@dataclass
class TaskNode:
    """A single step in a DAG workflow."""

    name: str
    fn: Callable[[dict[str, Any]], dict[str, Any]]
    depends_on: list[str] = field(default_factory=list)
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5


def topological_sort(nodes: list[TaskNode]) -> list[TaskNode]:
    """
    Validate dependencies and return nodes in topological execution order (Kahn's algorithm).
    Raises ValueError on duplicate names, unknown dependencies, or cyclic graphs.
    """
    node_map: dict[str, TaskNode] = {}
    for node in nodes:
        if node.name in node_map:
            raise ValueError(f"Duplicate task name in DAG: '{node.name}'")
        node_map[node.name] = node

    in_degree: dict[str, int] = {node.name: 0 for node in nodes}
    dependents: dict[str, list[str]] = {node.name: [] for node in nodes}

    for node in nodes:
        for dep in node.depends_on:
            if dep not in node_map:
                raise ValueError(f"Task '{node.name}' depends on unknown task '{dep}'")
            in_degree[node.name] += 1
            dependents[dep].append(node.name)

    queue: deque[str] = deque(name for name, deg in in_degree.items() if deg == 0)
    ordered: list[TaskNode] = []

    while queue:
        current = queue.popleft()
        ordered.append(node_map[current])
        for child in dependents[current]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                queue.append(child)

    if len(ordered) != len(nodes):
        raise ValueError("Cycle detected in workflow DAG")

    return ordered


class DAGExecutor:
    """Executes a validated DAG with task-level retries, skipping, and DB state persistence."""

    def __init__(self, db: Session | None, run_id: int | None, nodes: list[TaskNode]) -> None:
        self.db = db
        self.run_id = run_id
        self.ordered_nodes = topological_sort(nodes)
        self._records: dict[str, TaskExecution] = {}

    def _init_records(self) -> None:
        if self.db is None or self.run_id is None:
            return
        for node in self.ordered_nodes:
            rec = TaskExecution(
                run_id=self.run_id,
                task_name=node.name,
                depends_on=list(node.depends_on),
                status="pending",
                attempt=0,
                max_retries=node.max_retries,
            )
            self.db.add(rec)
            self._records[node.name] = rec
        self.db.commit()

    def execute(self, context: dict[str, Any]) -> dict[str, str]:
        """
        Run all DAG tasks in topological order.
        Returns a mapping of task_name -> final status ('success' | 'failed' | 'skipped').
        """
        self._init_records()
        statuses: dict[str, str] = {}

        for node in self.ordered_nodes:
            upstream_failed = [dep for dep in node.depends_on if statuses.get(dep) != "success"]
            if upstream_failed:
                statuses[node.name] = "skipped"
                rec = self._records.get(node.name)
                if rec is not None and self.db is not None:
                    rec.status = "skipped"
                    rec.error_message = f"Skipped due to upstream task(s): {', '.join(upstream_failed)}"
                    rec.finished_at = datetime.now(timezone.utc)
                    self.db.commit()
                continue

            rec = self._records.get(node.name)
            started_at = datetime.now(timezone.utc)
            start_mono = time.monotonic()
            last_exc: Exception | None = None
            succeeded = False

            for attempt in range(1, node.max_retries + 2):
                if rec is not None and self.db is not None:
                    rec.attempt = attempt
                    rec.status = "running" if attempt == 1 else "retrying"
                    if rec.started_at is None:
                        rec.started_at = started_at
                    self.db.commit()

                try:
                    summary = node.fn(context) or {}
                    statuses[node.name] = "success"
                    succeeded = True
                    if rec is not None and self.db is not None:
                        rec.status = "success"
                        rec.finished_at = datetime.now(timezone.utc)
                        rec.duration_ms = int((time.monotonic() - start_mono) * 1000)
                        rec.output_summary = summary
                        rec.error_message = None
                        self.db.commit()
                    break
                except Exception as exc:
                    last_exc = exc
                    if attempt <= node.max_retries:
                        wait_s = min(node.retry_backoff_seconds * (2 ** (attempt - 1)), 10.0)
                        if rec is not None and self.db is not None:
                            rec.status = "retrying"
                            rec.error_message = f"Attempt {attempt} failed: {exc}"
                            self.db.commit()
                        if wait_s > 0:
                            time.sleep(wait_s)
                    else:
                        break

            if not succeeded:
                statuses[node.name] = "failed"
                if rec is not None and self.db is not None:
                    rec.status = "failed"
                    rec.finished_at = datetime.now(timezone.utc)
                    rec.duration_ms = int((time.monotonic() - start_mono) * 1000)
                    rec.error_message = str(last_exc)[:1000] if last_exc else "Task failed"
                    self.db.commit()

        return statuses
