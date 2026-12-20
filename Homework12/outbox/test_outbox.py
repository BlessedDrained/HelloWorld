"""Level 2 tests (fakes, no DB/RabbitMQ needed).

The real SQL is in schema.sql / app.py / relay.py; these tests pin the
two properties that matter: one transaction for fact+outbox, and
at-least-once republishing after a crash between publish and mark.
"""

import pytest

from app import create_job
from publisher import FakePublisher
from relay import poll_once


class FakeConn:
    """Records statements; `with conn:` commits or rolls back."""

    def __init__(self, fail_on=None):
        self.statements, self.fail_on, self.committed, self.rolled_back = [], fail_on, False, False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type:
            self.rolled_back = True
        else:
            self.committed = True
        return False

    def execute(self, sql, params=()):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("boom")
        self.statements.append(sql)


def test_create_job_writes_fact_and_outbox_in_one_transaction():
    conn = FakeConn()
    create_job(conn, "generate report")
    assert len(conn.statements) == 2  # jobs INSERT + outbox INSERT
    assert conn.committed and not conn.rolled_back


def test_create_job_rolls_back_if_outbox_insert_fails():
    conn = FakeConn(fail_on="INSERT INTO outbox")
    with pytest.raises(RuntimeError):
        create_job(conn, "generate report")
    assert conn.rolled_back and not conn.committed  # jobs row must not survive alone


def test_relay_republishes_after_crash_between_publish_and_mark():
    rows = [{"id": "o1", "event_type": "JobAccepted", "payload": {"id": "j1"}}]
    publisher = FakePublisher()
    marked, crashes = [], {"left": 1}

    def mark(row):
        if crashes["left"]:
            crashes["left"] -= 1
            raise RuntimeError("relay died after publish, before mark")
        marked.append(row["id"])

    with pytest.raises(RuntimeError):
        poll_once(lambda: rows, mark, publisher)  # crash: published, unmarked
    assert len(publisher.calls) == 1 and marked == []

    poll_once(lambda: rows, mark, publisher)  # restart: same event again
    assert len(publisher.calls) == 2 and marked == ["o1"]
