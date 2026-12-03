"""Durable PostgreSQL-backed job queue and worker.

* Jobs are rows in ``jobs``; they survive restarts and redeploys (no in-memory queue).
* Claiming uses ``FOR UPDATE SKIP LOCKED`` so several workers never take the same job.
* A partial unique index on ``dedupe_key`` (status = 'queued') prevents duplicate queued jobs, and the
  claim query skips a job while another job with the same key is running. The workflow engine also
  takes a PostgreSQL advisory lock per execution, so an execution can never run twice concurrently.
* Running jobs refresh ``locked_at``; a job whose lock is older than the visibility timeout (its worker
  died) is re-queued by ``recover_stale_jobs`` and the engine resumes from the persisted node state.

The worker runs embedded in the web process (Render free tier has no background-worker service) or
standalone via ``python -m app.worker``.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import Job, JobStatus, WorkerHeartbeat

log = logging.getLogger(__name__)


class RetryableJobError(Exception):
    """Raise from a handler for transient failures."""


@dataclass
class ClaimedJob:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


Handler = Callable[[ClaimedJob], None]
_handlers: dict[str, Handler] = {}


def register(kind: str, handler: Handler) -> None:
    _handlers[kind] = handler


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any],
    *,
    workspace_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    delay_seconds: float = 0,
) -> bool:
    """Queue a job in the caller's transaction. Returns False if an identical job is already queued."""
    now = datetime.now(UTC)
    stmt = (
        pg_insert(Job)
        .values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            kind=kind,
            payload=payload,
            dedupe_key=dedupe_key,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=get_settings().job_max_attempts,
            run_after=now + timedelta(seconds=delay_seconds),
            created_at=now,
            last_error="",
        )
        .on_conflict_do_nothing(
            index_elements=["dedupe_key"], index_where=text("status = 'queued' AND dedupe_key IS NOT NULL")
        )
    )
    result = db.execute(stmt)
    return bool(result.rowcount)  # type: ignore[attr-defined]


_CLAIM_SQL = text(
    """
    UPDATE jobs SET status = 'running', locked_at = now(), locked_by = :worker, attempts = attempts + 1
    WHERE id = (
        SELECT j.id FROM jobs j
        WHERE j.status = 'queued' AND j.run_after <= now()
          AND (j.dedupe_key IS NULL OR NOT EXISTS (
                SELECT 1 FROM jobs r WHERE r.dedupe_key = j.dedupe_key AND r.status = 'running'))
        ORDER BY j.run_after, j.created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id, kind, payload, attempts, max_attempts
    """
)


def claim_job(worker_id: str) -> ClaimedJob | None:
    with session_scope() as db:
        row = db.execute(_CLAIM_SQL, {"worker": worker_id}).first()
        if row is None:
            return None
        return ClaimedJob(
            id=row.id,
            kind=row.kind,
            payload=dict(row.payload),
            attempts=row.attempts,
            max_attempts=row.max_attempts,
        )


def _finish(job_id: uuid.UUID, status: JobStatus, error: str = "") -> None:
    with session_scope() as db:
        db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                status=status.value, finished_at=datetime.now(UTC), locked_at=None, last_error=error[:2000]
            )
        )


def _requeue(job_id: uuid.UUID, attempts: int, error: str) -> bool:
    delay = min(120, 5 * (2 ** max(0, attempts - 1)))
    with session_scope() as db:
        job = db.get(Job, job_id)
        if job is None:
            return False
        if job.dedupe_key and db.scalar(
            select(Job.id).where(Job.dedupe_key == job.dedupe_key, Job.status == "queued", Job.id != job_id)
        ):
            job.status, job.finished_at, job.last_error = "succeeded", datetime.now(UTC), "superseded"
            return False
        job.status = JobStatus.QUEUED.value
        job.locked_at = None
        job.locked_by = None
        job.run_after = datetime.now(UTC) + timedelta(seconds=delay)
        job.last_error = error[:2000]
        return True


def execute_job(job: ClaimedJob) -> JobStatus:
    handler = _handlers.get(job.kind)
    if handler is None:
        _finish(job.id, JobStatus.FAILED, f"no handler for {job.kind}")
        return JobStatus.FAILED
    try:
        handler(job)
    except RetryableJobError as exc:
        message = str(exc) or type(exc).__name__
        will_retry = job.attempts < job.max_attempts and _requeue(job.id, job.attempts, message)
        if not will_retry:
            _finish(job.id, JobStatus.FAILED, message)
        log.warning("job %s (%s) transient failure, retry=%s: %s", job.id, job.kind, will_retry, message)
        return JobStatus.QUEUED if will_retry else JobStatus.FAILED
    except Exception as exc:
        log.exception("job %s (%s) failed", job.id, job.kind)
        _finish(job.id, JobStatus.FAILED, str(exc) or type(exc).__name__)
        return JobStatus.FAILED
    _finish(job.id, JobStatus.SUCCEEDED)
    return JobStatus.SUCCEEDED


def recover_stale_jobs() -> int:
    """Re-queue jobs whose worker stopped refreshing the lock (crash, redeploy, OOM)."""
    cutoff = datetime.now(UTC) - timedelta(seconds=get_settings().job_visibility_timeout_seconds)
    with session_scope() as db:
        stale = db.scalars(
            select(Job)
            .where(Job.status == "running", Job.locked_at < cutoff)
            .with_for_update(skip_locked=True)
        ).all()
        snapshot = [(j.id, j.attempts, j.max_attempts) for j in stale]
    for job_id, attempts, max_attempts in snapshot:
        message = "The worker stopped while processing this job"
        if not (attempts < max_attempts and _requeue(job_id, attempts, message)):
            _finish(job_id, JobStatus.FAILED, message)
    return len(snapshot)


class LockKeeper:
    """Refreshes a running job's lock (and the worker heartbeat) in the background."""

    def __init__(self, job_id: uuid.UUID, worker_id: str, interval: float = 20.0) -> None:
        self.job_id, self.worker_id, self.interval = job_id, worker_id, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"lock-{job_id}")

    def __enter__(self) -> LockKeeper:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                with session_scope() as db:
                    now = datetime.now(UTC)
                    db.execute(
                        update(Job)
                        .where(Job.id == self.job_id, Job.status == "running")
                        .values(locked_at=now)
                    )
                    db.execute(
                        update(WorkerHeartbeat)
                        .where(WorkerHeartbeat.worker_id == self.worker_id)
                        .values(last_seen=now)
                    )
            except Exception:  # pragma: no cover - best effort
                log.exception("failed to refresh job lock")


def _load_handlers() -> None:
    from app.engine import runner  # noqa: F401 - registers the execution handler


class Worker:
    def __init__(self, mode: str = "embedded", threads: int | None = None) -> None:
        self.mode = mode
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.threads = max(1, threads or get_settings().worker_threads)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.processed = 0
        self._lock = threading.Lock()

    def start(self) -> None:
        _load_handlers()
        self._threads = [
            threading.Thread(target=self.run_forever, args=(i,), daemon=True, name=f"af-worker-{i}")
            for i in range(self.threads)
        ]
        for t in self._threads:
            t.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=timeout)

    def _heartbeat(self) -> None:
        with session_scope() as db:
            now = datetime.now(UTC)
            stmt = pg_insert(WorkerHeartbeat).values(
                worker_id=self.worker_id,
                hostname=socket.gethostname()[:200],
                mode=self.mode,
                started_at=now,
                last_seen=now,
                jobs_processed=self.processed,
            )
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["worker_id"], set_={"last_seen": now, "jobs_processed": self.processed}
                )
            )
            db.execute(text("DELETE FROM worker_heartbeats WHERE last_seen < now() - interval '1 day'"))

    def run_once(self) -> bool:
        job = claim_job(self.worker_id)
        if job is None:
            return False
        with LockKeeper(job.id, self.worker_id):
            execute_job(job)
        with self._lock:
            self.processed += 1
        return True

    def run_forever(self, index: int = 0) -> None:
        poll = get_settings().worker_poll_seconds
        last_maintenance = 0.0
        log.info("worker %s thread %d started (%s)", self.worker_id, index, self.mode)
        while not self._stop.is_set():
            try:
                now = datetime.now(UTC).timestamp()
                if index == 0 and now - last_maintenance > 30:
                    self._heartbeat()
                    recover_stale_jobs()
                    from app.services.maintenance import run_maintenance

                    run_maintenance()
                    last_maintenance = now
                if not self.run_once():
                    self._stop.wait(poll)
            except Exception:
                log.exception("worker loop error")
                self._stop.wait(min(30.0, poll * 5))
        log.info("worker %s thread %d stopped", self.worker_id, index)


def run_pending_jobs(max_jobs: int = 100) -> int:
    """Synchronously drain the queue (used by tests and scripts)."""
    _load_handlers()
    worker = Worker(mode="inline", threads=1)
    count = 0
    while count < max_jobs and worker.run_once():
        count += 1
    return count
