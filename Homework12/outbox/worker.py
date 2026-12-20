"""Service B (unchanged contract from Homework10): tasks -> sleep 2-3s
-> publish JobCompleted to results -> ack. The at-least-once guarantee
comes from manual ack; idempotency lives in Service A (processed_events).
"""

import json
import os
import random
import time
from datetime import datetime, timezone

import pika


def main() -> None:
    conn = pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("RABBIT_HOST", "rabbitmq"),
        credentials=pika.PlainCredentials("guest", "guest"),
        heartbeat=300, blocked_connection_timeout=0))
    ch = conn.channel()
    for queue in ("tasks", "results"):
        ch.queue_declare(queue=queue, durable=True)
    ch.basic_qos(prefetch_count=1)

    def on_task(_ch, method, _props, body):
        task = json.loads(body)
        print(f"[service-b] processing {task['id']}: {task['topic']}", flush=True)
        time.sleep(random.randint(2, 3))  # simulated slow work
        result = f"Processed '{task['topic']}' successfully at {datetime.now(timezone.utc).isoformat()}"
        _ch.basic_publish(exchange="", routing_key="results", body=json.dumps({
            "eventId": f"{task['id']}-completed", "jobId": task["id"],
            "result": result, "completedAt": datetime.now(timezone.utc).isoformat()}),
            properties=pika.BasicProperties(delivery_mode=2))
        _ch.basic_ack(delivery_tag=method.delivery_tag)

    ch.basic_consume(queue="tasks", on_message_callback=on_task, auto_ack=False)
    print("[service-b] waiting on 'tasks'...", flush=True)
    ch.start_consuming()


if __name__ == "__main__":
    main()
