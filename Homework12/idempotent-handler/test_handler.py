"""Level 1: the same event delivered twice -> state changes exactly once."""

from handler import apply_job_completed, apply_job_failed
from store import JobRecord, JobStore, ProcessedEvents


def _setup():
    store, processed = JobStore(), ProcessedEvents()
    store.add(JobRecord(id="j1", topic="generate report", status="ACCEPTED"))
    return store, processed


def test_job_completed_delivered_twice_is_noop_second_time():
    store, processed = _setup()
    event = {"eventId": "e1", "jobId": "j1", "result": "ok", "completedAt": "2026-12-20T10:00:00Z"}

    assert apply_job_completed(store, processed, event) is True
    snapshot = (store.get("j1").status, store.get("j1").result, store.get("j1").completed_at)

    # Second delivery, even with a different payload, must not overwrite.
    assert apply_job_completed(store, processed, {**event, "result": "DIFFERENT", "completedAt": "later"}) is False
    assert (store.get("j1").status, store.get("j1").result, store.get("j1").completed_at) == snapshot


def test_job_failed_after_done_is_ignored():
    store, processed = _setup()
    assert apply_job_completed(store, processed, {"eventId": "e1", "jobId": "j1", "result": "ok", "completedAt": "t"}) is True
    assert apply_job_failed(store, processed, {"eventId": "e2", "jobId": "j1", "error": "boom"}) is False
    assert store.get("j1").status == "DONE"


def test_job_failed_delivered_twice_is_noop_second_time():
    store, processed = _setup()
    event = {"eventId": "e1", "jobId": "j1", "error": "boom"}
    assert apply_job_failed(store, processed, event) is True
    assert apply_job_failed(store, processed, {**event, "error": "other"}) is False
    assert store.get("j1").status == "FAILED" and store.get("j1").result == "boom"
