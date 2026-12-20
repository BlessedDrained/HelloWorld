"""Idempotent application of JobCompleted / JobFailed facts.

At-least-once delivery (RabbitMQ re-publishes an unacked message, the
outbox relay re-publishes after a crash) means the same event can
arrive twice.  The effect must be applied exactly once:

1. Idempotency key = ``eventId`` (falls back to ``jobId``: one
   completion per job).  A second delivery is dropped by
   ``processed_events``.
2. Status guard: a ``DONE`` job is never overwritten, and a
   ``JobFailed`` arriving after ``DONE`` is ignored.
3. Upsert semantics: the first delivery wins; later duplicates keep
   the original ``result`` / ``completedAt`` untouched.

Returns True if this delivery changed state, False for a duplicate.
"""

from __future__ import annotations

from store import JobStore, ProcessedEvents


def _key(event: dict) -> str:
    return event.get("eventId") or event.get("jobId") or event.get("id") or ""


def apply_job_completed(store: JobStore, processed: ProcessedEvents, event: dict) -> bool:
    key = _key(event)
    if not key or processed.seen(key):
        return False
    job = store.get(event.get("jobId") or event.get("id") or "")
    changed = job is not None and job.status != "DONE"
    if changed:
        job.status = "DONE"
        job.result = str(event.get("result"))
        job.completed_at = event.get("completedAt")
    processed.mark(key)
    return changed


def apply_job_failed(store: JobStore, processed: ProcessedEvents, event: dict) -> bool:
    key = _key(event)
    if not key or processed.seen(key):
        return False
    job = store.get(event.get("jobId") or event.get("id") or "")
    if job is not None and job.status not in ("DONE", "FAILED"):
        job.status = "FAILED"
        job.result = str(event.get("error") or event.get("result") or "")
    processed.mark(key)
    return job is not None and job.status == "FAILED"
