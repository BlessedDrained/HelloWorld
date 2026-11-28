import os
import uuid
import json
import threading
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from fastapi.responses import JSONResponse
import pika


# ── In-memory job store ───────────────────────────────────────────
class JobRecord(BaseModel):
    id: str
    topic: str           # user-provided topic / subject
    status: str          # ACCEPTED | DONE
    result: str | None = None
    completed_at: str | None = None


_jobs_db: dict[str, JobRecord] = {}

# ── RabbitMQ config (env-overridable for local testing) ───────────
RABBIT_HOST = os.getenv("RABBIT_HOST", "rabbitmq")
RABBIT_PORT = int(os.getenv("RABBIT_PORT", "5672"))
RABBIT_USER = os.getenv("RABBIT_USER", "rabbitmq")
RABBIT_PASS = os.getenv("RABBIT_PASS", "guest")


def _params():
    return pika.ConnectionParameters(
        host=RABBIT_HOST,
        port=RABBIT_PORT,
        credentials=pika.PlainCredentials(RABBIT_USER, RABBIT_PASS),
        heartbeat=300,
        blocked_connection_timeout=0,
    )


# ── Publish connection — reused safely with lock ──────────────────
_pub_conn: pika.BlockingConnection | None = None
_pub_ch: pika.channel.Channel | None = None
_pub_lock = threading.Lock()


def get_publish_channel() -> pika.channel.Channel:
    """Return a live publish channel; reconnects if the previous one died."""
    global _pub_conn, _pub_ch
    with _pub_lock:
        try:
            if (_pub_conn is not None and _pub_conn.is_open
                    and _pub_ch is not None and _pub_ch.is_open):
                return _pub_ch  # still alive, reuse it
        except Exception:
            pass

        # Reconnect from scratch
        try:
            if _pub_conn and _pub_conn.is_open:
                _pub_conn.close()
        except Exception:
            pass

        print("[service-a-api] Connecting to RabbitMQ...", flush=True)
        _pub_conn = pika.BlockingConnection(_params())
        _pub_ch = _pub_conn.channel()
        _pub_ch.queue_declare(queue="tasks", durable=True)
        _pub_ch.queue_declare(queue="results", durable=True)
        print("[service-a-api] Publisher connected & queues declared.", flush=True)
        return _pub_ch


# ── Result consumer (separate thread / connection) ────────────────
_consumer_started = False
_consumed_lock = threading.Lock()


def _on_job_completed(channel, method, properties, body):
    """Callback invoked in the consumer thread."""
    try:
        msg = json.loads(body.decode())
        job_id = msg.get("jobId") or msg.get("id")
        result_val = msg.get("result")
        completed_at = msg.get("completedAt") or msg.get("timestamp")

        if job_id and job_id in _jobs_db:
            rec = _jobs_db[job_id]
            rec.status = "DONE"
            rec.result = str(result_val)
            rec.completed_at = completed_at
            print(f"[service-a-api] Updated job {job_id} -> DONE  result={rec.result}", flush=True)

        channel.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as e:
        print(f"[service-a-api] Error processing result: {e}", flush=True)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


async def start_result_consumer():
    global _consumer_started
    with _consumed_lock:
        if _consumer_started:
            return
        ensure_publishers_exist()   # declare queues before consuming
        c_conn = pika.BlockingConnection(_params())
        c_ch = c_conn.channel()
        c_ch.queue_declare(queue="results", durable=True)
        c_ch.basic_qos(prefetch_count=1)
        c_ch.basic_consume(queue="results", on_message_callback=_on_job_completed)

        t = threading.Thread(target=lambda: (c_ch.start_consuming(), None), daemon=True)
        t.start()
        _consumer_started = True
        print("[service-a-api] Result consumer thread started.", flush=True)


def ensure_publishers_exist():
    """Ensure at least one connection exists to declare queues."""
    try:
        get_publish_channel()     # creates first connection / declares queues
    finally:
        pass  # don't care about the returned value here


# ── FastAPI application ───────────────────────────────────────────
app = FastAPI(title="Service A — Job API")


class CreateJobRequest(BaseModel):
    topic: str


@app.post("/jobs")
async def create_job(req: CreateJobRequest):
    """Accept a new task and publish it to the `tasks` queue. Responds 202 immediately."""
    await start_result_consumer()

    job_id = uuid.uuid4().hex[:12]
    created_at = datetime.now(timezone.utc).isoformat()

    rec = JobRecord(
        id=job_id,
        topic=req.topic,
        status="ACCEPTED",
        result=None,
        completed_at=None,
    )
    _jobs_db[job_id] = rec

    msg_body = json.dumps({
        "id": job_id,
        "topic": req.topic,
        "createdAt": created_at,
    }).encode("utf-8")

    try:
        ch_pub = get_publish_channel()   # reconnect if needed before every publish for safety
        ch_pub.basic_publish(
            exchange="",
            routing_key="tasks",
            body=msg_body,
            properties=pika.BasicProperties(delivery_mode=2),   # persistent delivery
        )
        print(f"[service-a-api] Published task {job_id} -> queue 'tasks'", flush=True)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"RabbitMQ publish failed: {exc}")

    return JSONResponse(
        content={"id": job_id, "status": "ACCEPTED"},
        status_code=202,  # Accepted — async processing started
    )


@app.get("/jobs/{job_id}")
async def get_job(job_id: str):
    """Return current job state (in-memory only)."""
    if job_id not in _jobs_db:
        raise HTTPException(status_code=404, detail="Job not found")

    rec = _jobs_db[job_id]
    resp: dict = {
        "id": rec.id,
        "topic": rec.topic,
        "status": rec.status,
    }
    if rec.result is not None:
        resp["result"] = rec.result
    if rec.completed_at is not None:
        resp["completedAt"] = rec.completed_at
    return resp
