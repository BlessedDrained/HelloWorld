"""In-memory stand-ins for the DB tables used by the idempotent handler.

In production (see ../outbox) these become real tables:
``jobs`` and ``processed_events(event_id PRIMARY KEY)``.
The handler only depends on this small interface, so swapping the
in-memory implementation for PostgreSQL does not change its logic.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class JobRecord:
    id: str
    topic: str
    status: str  # ACCEPTED | PROCESSING | DONE | FAILED
    result: str | None = None
    completed_at: str | None = None


class JobStore:
    """jobs table: one row per job, keyed by id."""

    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}

    def add(self, job: JobRecord) -> None:
        self._jobs[job.id] = job

    def get(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)


class ProcessedEvents:
    """processed_events table: event_id is the PRIMARY KEY.

    The first delivery inserts the row; a second delivery of the same
    event_id hits the unique constraint and is a no-op.
    """

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def seen(self, event_id: str) -> bool:
        return event_id in self._seen

    def mark(self, event_id: str) -> None:
        self._seen.add(event_id)
