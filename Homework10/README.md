# Homework10 — Async Task Processing Pipeline

Два сервиса (API приёма задач + обработчик), соединённые через RabbitMQ. Запуск одной командой.

## Архитектура

```
[POST /jobs] → Service A (FastAPI) ──→ [queue: tasks] ←── Service B (pika worker)
                                                        │
                                                    ~2-3 сек обработка
                                                        │
                                            [publish → queue: results] → Service A (consumer)
                                                                                   ↓
                                                                          GET /jobs/{id} → DONE
```

**Service A (`service-a-api`)** — REST API для создания и проверки статуса задач.
Принимает POST, публикует сообщение в очередь `tasks`, сразу отвечает 202 Accepted.
Слушает очередь `results`, обновляет статус задачи на DONE когда воркер завершил обработку.
Хранит состояние в памяти (без БД).

**Service B (`service-b-worker`)** — фоновый обработчик. Слушает очередь `tasks`,
«обрабатывает» задачу (заглушка с задержкой 2–3 сек), публикурует результат в очередь `results`.

**RabbitMQ** — брокер сообщений. Management UI доступен по адресу http://localhost:15672
(логин/пароль: guest/guest).

## Запуск

```bash
cd Homework10
podman compose up -d --build
# или docker compose up -d --build
```

Все три контейнера запустятся автоматически:
- `rabbitmq-hw10` — RabbitMQ + management UI (:15672)
- `service-a-api` — FastAPI REST endpoint (:8000)
- `service-b-worker` — background worker

Остановить:
```bash
podman compose down
```

## curl-сценарий

### 1. Создать задачу → мгновенный ответ 202 Accepted

```bash
$ curl -X POST http://localhost:8000/jobs \
       -H 'Content-Type: application/json' \
       -d '{"topic": "generate report"}'
{"id":"a1b2c3","status":"ACCEPTED"}
```

Ответ приходит **мгновенно**, потому что задача только опубликована в очередь, но ещё не обработана воркером. HTTP статус: **202 Accepted**.

### 2. Проверить статус через ~3 секунды → DONE с результатом

```bash
$ sleep 4 && curl http://localhost:8000/jobs/a1b2c3
{
  "id": "a1b2c3",
  "topic": "generate report",
  "status": "DONE",
  "result": "Processed 'generate report' successfully at ...",
  "completedAt": "..."
}
```

Воркер обрабатывает задачу 2–3 секунды (заглушка), затем публикует результат обратно через очередь `results`. Service A получает его и обновляет статус на `DONE`.

## Очереди в Management UI

Management UI доступен по адресу **http://localhost:15672**
Логин/пароль: `guest` / `guest`

- **Очередь `tasks`** — сюда service-A публикует новые задачи. Видна во вкладке Queues.
- **Очередь `results`** — сюда service-B публикует результаты обработки. Также видна в Queues.

Проверка очередей из командной строки:
```bash
curl -sfu guest:guest http://localhost:15672/api/queues | python3 -m json.tool
# или более читаемо:
curl -sfu guest:guest http://localhost:15672/api/queues \
  | python3 -c "import sys,json; [print(f'{q[\"name\"]}: {q.get(\"messages\",0)} msg(s)') for q in json.load(sys.stdin)]"
```

## Почему POST отвечает 202?

POST `/jobs` возвращает HTTP 202 Accepted потому что обработка асинхронная: задача принята, отправлена в очередь, но ещё не выполнена. Клиент может опросить GET `/jobs/{id}` чтобы узнать результат позже. Это классический паттерн для long-running задач.

## Гарантия доставки (at-least-once)

### Что будет если Service B упадёт в середине обработки?

Service B использует **ручной ACK** (`auto_ack=False`). Порядок операций при обработке задачи:

1. Получает сообщение из `tasks`
2. Обрабатывает задачу (~2–3 сек)
3. Публикует результат в `results`
4. Отправляет ACK воркеру RabbitMQ

Если сервис падает **до шага 4**, RabbitMQ видит unacked-сообщение и перепубликует его другому доступному воркеру. Задача обработается повторно — это гарантия at-least-once delivery.

### Защита от дублей

Service A хранит результаты по уникальному ID задачи в памяти. При получении результата с уже известным ID он просто перезаписывает запись тем же значением. Двойная обработка воркера → двойной publish результатов → service-A обновляет ту же запись один раз. Результат идентичен, состояние корректно.

```python
# В _on_job_completed callback (service-a-api/main.py):
if job_id and job_id in _jobs_db:
    rec = _jobs_db[job_id]      # существующая запись
    rec.status = "DONE"          # перезапись того же значения
    ...
```

## Структура проекта

```
Homework10/
├── docker-compose.yml              # запуск всех трёх контейнеров
│
├── service-a-api/                  # Service A: REST API
│   ├── Dockerfile
│   ├── requirements.txt            # fastapi, uvicorn, pika, pydantic
│   └── main.py                     # FastAPI + pika consumer/publisher
│
└── service-b-worker/               # Service B: фоновый обработчик
    ├── Dockerfile
    ├── requirements.txt            # pika
    └── main.py                     # pika blocking consumer
```
