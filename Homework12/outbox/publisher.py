"""Publishers: protocol + RabbitMQ implementation + test fake.

The relay depends only on ``Publisher.publish(routing_key, payload)``,
so tests can use FakePublisher and production uses PikaPublisher.
"""

from __future__ import annotations

import json
import os
from typing import Protocol


class Publisher(Protocol):
    def publish(self, routing_key: str, payload: dict) -> None: ...


class PikaPublisher:
    """One reused pika channel; queues declared once, durable."""

    def __init__(self) -> None:
        import pika

        self._pika = pika
        conn = pika.BlockingConnection(pika.ConnectionParameters(
            host=os.getenv("RABBIT_HOST", "rabbitmq"),
            credentials=pika.PlainCredentials(
                os.getenv("RABBIT_USER", "guest"), os.getenv("RABBIT_PASS", "guest")),
            heartbeat=300, blocked_connection_timeout=0))
        self._ch = conn.channel()
        for queue in ("tasks", "results"):
            self._ch.queue_declare(queue=queue, durable=True)

    def publish(self, routing_key: str, payload: dict) -> None:
        self._ch.basic_publish(exchange="", routing_key=routing_key,
                               body=json.dumps(payload).encode(),
                               properties=self._pika.BasicProperties(delivery_mode=2))


class FakePublisher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def publish(self, routing_key: str, payload: dict) -> None:
        self.calls.append((routing_key, payload))
