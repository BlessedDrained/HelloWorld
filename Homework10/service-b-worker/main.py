import os
import sys
import time
import random
import json
from datetime import datetime, timezone

import pika


# ── RabbitMQ config (env-overridable) ─────────────────────────────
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


def process_task(task_data):
    """Simulate slow processing of a task (stub)."""
    topic = task_data.get("topic", "")
    job_id = task_data.get("id", "?")
    print(f"[service-b-worker] Processing job {job_id}: topic='{topic}'", flush=True)

    # Simulated work: 2-3 seconds delay with logging every second
    duration = random.randint(2, 3)
    for i in range(duration):
        time.sleep(1)
        elapsed = i + 1
        print(f"  [service-b-worker] ... still working on job {job_id} ({elapsed}/{duration}s)", flush=True)

    result_text = f"Processed '{task_data['topic']}' successfully at {datetime.now(timezone.utc).isoformat()}"
    print(f"[service-b-worker] Job {job_id} finished. Result: {result_text}", flush=True)
    return result_text


def main():
    connection = None
    channel = None
    max_retries = 30
    for i in range(max_retries):
        try:
            connection = pika.BlockingConnection(_params())
            break
        except Exception as e:
            print(f"[service-b-worker] Connection attempt {i+1}/{max_retries} failed ({e}), retrying...", flush=True)
            time.sleep(2)
    else:
        raise RuntimeError("Failed to connect to RabbitMQ after {} attempts".format(max_retries))
    channel = connection.channel()

    # Declare queues (idempotent; results is also bound via default-exchange auto-routing)
    channel.queue_declare(queue="tasks", durable=True)
    channel.queue_declare(queue="results", durable=True)
    print("[service-b-worker] Queues 'tasks' and 'results' ready.", flush=True)

    channel.basic_qos(prefetch_count=1)

    def on_task_received(ch, msg_method, props, body):
        """Callback: process the task and publish result back to 'results'."""
        try:
            task_data = json.loads(body.decode())
            job_id = task_data.get("id") or task_data.get("jobId")
            if not job_id:
                raise ValueError("No id field in received task message")

            # At-least-once: process -> publish -> ack (in this order!)
            result_text = process_task(task_data)

            completed_at = datetime.now(timezone.utc).isoformat()
            result_msg = json.dumps({
                "jobId": job_id,
                "result": result_text,
                "completedAt": completed_at,
            }, ensure_ascii=False).encode("utf-8")

            ch.basic_publish(
                exchange="",
                routing_key="results",
                body=result_msg,
                properties=pika.BasicProperties(delivery_mode=2),   # persistent
            )
            print(f"[service-b-worker] Published result for job {job_id} -> 'results'", flush=True)

            ch.basic_ack(delivery_tag=msg_method.delivery_tag)
            print(f"[service-b-worker] Acked task message for job {job_id}", flush=True)

        except Exception as exc:
            print(f"[service-b-worker] Error processing task: {exc}", flush=True)
            ch.basic_nack(delivery_tag=msg_method.delivery_tag, requeue=False)

    channel.basic_consume(
        queue="tasks",
        on_message_callback=on_task_received,
        auto_ack=False,  # manual ack for at-least-once guarantee
    )

    print("[service-b-worker] Waiting for tasks on 'tasks' queue...", flush=True)
    try:
        channel.start_consuming()
    except KeyboardInterrupt:
        print("\n[service-b-worker] Shutting down.", flush=True)
        connection.close()


if __name__ == "__main__":
    main()
