# Homework12 — Сага, outbox и идемпотентность поверх ДЗ-10

Основа — [Homework10](../Homework10): Service A (FastAPI + pika, `POST /jobs` → 202),
Service B (pika worker), RabbitMQ. Здесь проектируются три паттерна пары 12:
сага с компенсациями, transactional outbox и идемпотентный обработчик.
Схемы — Mermaid в [`diagrams/`](diagrams/).

## Сага, outbox, идемпотентность

### 1. Сквозная операция

Сценарий: **заказ → оплата → доставка → уведомление** (участники —
сервисы заказа, оплаты, доставки и уведомлений; в мире ДЗ-10 это те же
`Service A`/`Service B`, только шаги расписаны подробнее).

| Шаг | Локальная транзакция | Событие-факт | Компенсация | Видимое промежуточное состояние |
|---|---|---|---|---|
| 1. Заказ и резерв склада | заказ + резерв в одной БД-транзакции сервиса заказа | `OrderCreated` | `ReservationReleased`, `OrderCancelled` | `RESERVED` |
| 2. Оплата | списание в БД платёжного сервиса | `PaymentCharged` | `PaymentRefunded` | `PAID` |
| 3. Доставка | создание отправления в БД доставки | `DeliveryShipped` | `ShipmentCancelled` (возврат) | `SHIPPED` |
| 4. Уведомление и завершение | пометка `COMPLETED` в БД заказа | `NotificationSent`, `OrderCompleted` | `CorrectionNotificationSent` («заказ отменён») | `COMPLETED` |

Компенсация есть у каждого шага, изменившего состояние. При сбое шага
2–4 компенсации идут **в обратном порядке**: например, сбой доставки →
`PaymentRefunded` → `ReservationReleased` → `COMPENSATED`. Шаг 4 не
изменяет деньги/склад, поэтому его компенсация — только корректирующее
уведомление.

![Сага](diagrams/saga.mmd)

### 2. Хореография или оркестрация?

**Хореография.** Цепочка линейна: каждый участник знает следующий шаг и
свою компенсацию, ветвлений нет — сбой любого шага просто публикует
событие-компенсацию, и цепочка идёт назад. Координатор добавил бы
единственную точку отказа и новый сервис ради одного сценария, а
обработчик компенсации всё равно пришлось бы писать в каждом сервисе.
Оркестрация оправдана, когда появятся условные ветки (например,
«премиум-заказ → экспресс-доставка») или нужны таймауты/повторы с
центральным управлением — тогда координатор берёт на себя порядок и
повторы, а участники только выполняют команды.

### 3. Outbox

**Точки двойной записи в ДЗ-10:**

- `service-a-api/main.py:149` — запись в `_jobs_db`, затем `:158–164`
  `basic_publish` в `tasks`. Краш между ними → задача в памяти, но
  сообщения нет (или наоборот: publish успешен, памяти нет).
- `service-b-worker/main.py:86–94` — publish в `results` и `ack`;
  `_on_job_completed` в A — мутация записи и `ack`.

**Таблица `outbox`** (`outbox/schema.sql`): `id` (UUID), `aggregate_id`,
`event_type`, `payload` (JSONB), `attempts`, `created_at`,
`published_at` (NULL = не опубликовано).

**Релей** (`outbox/relay.py`): поллер читает `published_at IS NULL`
(`FOR UPDATE SKIP LOCKED`) → публикует в RabbitMQ → помечает
`published_at = now()`. В `app.create_job` факт (`jobs`) и строка
`outbox` пишутся в **одной транзакции** (`with conn:`) — commit только
при успехе обоих INSERT. Краш релея после publish, до отметки →
повторная публикация (at-least-once); потребитель переживает за счёт
идемпотентности.

![Outbox](diagrams/outbox.mmd)

### 4. Идемпотентность

| Повтор | Что будет | Защита |
|---|---|---|
| `JobCompleted` в Service A | без защиты — перезапись `result`/`completedAt` вторым значением; с защитой — no-op, первое значение сохраняется | `processed_events(event_id PK)`, проверка статуса (`DONE` не перетирается), upsert |
| `JobFailed` в Service A | без защиты — `DONE` откатится в `FAILED`; с защитой — игнорируется | статус-гард + `processed_events` |
| `tasks` в Service B | двойная обработка → два `JobCompleted` | claim по `job_id` до обработки; в A повтор всё равно no-op |

![Идемпотентность](diagrams/idempotency.mmd)

## Код

**Уровень 1 — идемпотентный обработчик** (`idempotent-handler/`):

```bash
python3 -m pip install pytest
cd idempotent-handler && python3 -m pytest -q
```

**Уровень 2 — outbox** (`outbox/`, PostgreSQL + релей):

```bash
cd outbox && python3 -m pip install -r requirements.txt && python3 -m pytest -q
podman compose up -d --build   # postgres + rabbitmq + service-a + relay + service-b
curl -X POST localhost:8000/jobs -H 'Content-Type: application/json' -d '{"topic":"generate report"}'  # 202
# через ~3 сек:
curl localhost:8000/jobs/<id>  # DONE + result
# очереди tasks/results — http://localhost:15672 (guest/guest)
```

Уровень 3 (kompose) — не делался: критерии закрыты уровнями 1–2.

## Что сделано агентом, что — правками

Дизайн (сага, выбор хореографии, outbox, идемпотентность) и код — агент
по промту из условия ДЗ-12; правки человека — выбор сценария
(заказ → оплата → доставка → уведомление) и стека (Python + PostgreSQL).
Итоговые промты: «Берём ДЗ-10 и проектируем сагу, outbox и
идемпотентный обработчик: Часть 1 + Уровни 1–2, Python + PostgreSQL».

## Структура

```
Homework12/
├── README.md
├── diagrams/{saga,outbox,idempotency}.mmd
├── idempotent-handler/{store,handler}.py, test_handler.py
└── outbox/{app,relay,publisher,worker}.py, schema.sql, test_outbox.py,
    docker-compose.yml, Dockerfile, requirements.txt
```
