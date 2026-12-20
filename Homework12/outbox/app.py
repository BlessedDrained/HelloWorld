"""Service A (outbox version): POST /jobs writes fact + outbox in ONE
transaction; the relay (relay.py) publishes. No publish in the request
path -> no dual-write window between the DB and RabbitMQ."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://app:app@postgres:5432/app")
RABBIT_HOST = os.getenv("RABBIT_HOST", "rabbitmq")


def connect():
    return psycopg.connect(DATABASE_URL)


def init_db(conn) -> None:
    conn.execute(Path(__file__).with_name("schema.sql").read_text())
    conn.commit()


def create_job(conn, topic: str) -> str:
    """Fact (jobs) + event (outbox) in a single transaction.

    ``with conn:`` commits only if BOTH inserts succeed; if the outbox
    insert fails, the jobs row rolls back too. The relay publishes
    later, so a crash between commit and publish is harmless.
    """
    job_id = uuid.uuid4().hex[:12]
    created_at = datetime.now(timezone.utc).isoformat()
    with conn:
        conn.execute("INSERT INTO jobs (id, topic) VALUES (%s, %s)", (job_id, topic))
        conn.execute(
            "INSERT INTO outbox (aggregate_id, event_type, payload) VALUES (%s, 'JobAccepted', %s)",
            (job_id, json.dumps({"id": job_id, "topic": topic, "createdAt": created_at})))
    return job_id


def apply_job_completed(conn, event: dict) -> bool:
    """Idempotent JobCompleted: processed_events(event_id PK) + status guard."""
    event_id = event.get("eventId") or event.get("jobId")
    with conn:
        cur = conn.execute(
            "INSERT INTO processed_events (event_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING event_id",
            (event_id,))
        if cur.fetchone() is None:
            return False  # duplicate delivery: first one already applied
        conn.execute(
            "UPDATE jobs SET status='DONE', result=%s, completed_at=%s "
            "WHERE id=%s AND status <> 'DONE'",
            (event.get("result"), event.get("completedAt"), event.get("jobId")))
    return True


def _on_job_completed(channel, method, _props, body):
    try:
        apply_job_completed(connect(), json.loads(body))
        channel.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as exc:
        print(f"[service-a] result error: {exc}", flush=True)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def start_result_consumer() -> None:
    import pika

    conn = pika.BlockingConnection(pika.ConnectionParameters(
        host=RABBIT_HOST, credentials=pika.PlainCredentials("guest", "guest"),
        heartbeat=300, blocked_connection_timeout=0))
    ch = conn.channel()
    ch.queue_declare(queue="results", durable=True)
    ch.basic_qos(prefetch_count=1)
    ch.basic_consume(queue="results", on_message_callback=_on_job_completed)
    threading.Thread(target=ch.start_consuming, daemon=True).start()


app = FastAPI(title="Service A — Job API (outbox)")


class CreateJobRequest(BaseModel):
    topic: str


@app.on_event("startup")
def _startup():
    init_db(connect())
    start_result_consumer()


@app.post("/jobs")
async def create(req: CreateJobRequest):
    return JSONResponse({"id": create_job(connect(), req.topic), "status": "ACCEPTED"}, status_code=202)


@app.get("/jobs/{job_id}")
async def get_job(job_id: str):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, topic, status, result, completed_at FROM jobs WHERE id=%s", (job_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    resp = {"id": row[0], "topic": row[1], "status": row[2]}
    if row[3] is not None:
        resp["result"], resp["completedAt"] = row[3], row[4]
    return resp
