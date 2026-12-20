"""Outbox relay: poll -> publish -> mark.

Crash window is intentional: if the relay dies AFTER publish but BEFORE
marking ``published_at``, the next poll re-publishes the same event
(at-least-once). Consumers must be idempotent (see processed_events).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

from publisher import PikaPublisher

# event_type -> RabbitMQ queue (default exchange, routing_key == queue)
ROUTES = {"JobAccepted": "tasks", "JobCompleted": "results", "JobFailed": "results"}


def poll_once(fetch_unpublished, mark_published, publisher) -> int:
    """One poll: publish every unpublished row, then mark it. Returns count."""
    published = 0
    for row in fetch_unpublished():
        publisher.publish(ROUTES[row["event_type"]], row["payload"])
        mark_published(row)  # if this raises, row stays unpublished -> republish
        published += 1
    return published


def fetch_unpublished_db(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, aggregate_id, event_type, payload FROM outbox "
            "WHERE published_at IS NULL ORDER BY created_at FOR UPDATE SKIP LOCKED")
        return [{"id": r[0], "aggregate_id": r[1], "event_type": r[2], "payload": r[3]}
                for r in cur.fetchall()]


def mark_published_db(conn, row) -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE outbox SET published_at = now(), attempts = attempts + 1 WHERE id = %s",
                    (row["id"],))
    conn.commit()


def poll_once_db(conn, publisher) -> int:
    return poll_once(lambda: fetch_unpublished_db(conn),
                     lambda row: mark_published_db(conn, row), publisher)


def main() -> None:
    import psycopg

    conn = psycopg.connect(os.getenv("DATABASE_URL", "postgresql://app:app@postgres:5432/app"))
    publisher = PikaPublisher()
    print("[relay] polling outbox...", flush=True)
    while True:
        try:
            poll_once_db(conn, publisher)
        except Exception as exc:  # keep polling; unpublished rows survive
            conn.rollback()  # aborted txn would poison every next poll
            print(f"[relay] poll failed: {exc}", flush=True)
        time.sleep(float(os.getenv("RELAY_INTERVAL_SEC", "1")))


if __name__ == "__main__":
    main()
