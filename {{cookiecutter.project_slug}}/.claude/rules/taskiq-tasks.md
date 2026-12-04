---
paths:
  - "**/tasks.py"
  - "**/tasks/**/*.py"
  - "**/worker.py"
---

# Background Tasks with Taskiq

A background task runs in another process, later, possibly more than once, and without the request that
caused it. Every rule here follows from one of those four facts. The broker is `app/worker.py` (Redis
streams, Redis result backend); the worker is a separate process (`taskiq worker app.worker:broker
--fs-discover`) that imports every `tasks.py` it finds.

## 1. Delivery is at-least-once: every task is idempotent

- **A task can run twice for the same message.** The worker acknowledges after saving the result
  (`--ack-type when_saved`, the default), and the Redis stream broker re-delivers any message left
  unacknowledged for longer than its `idle_timeout` (10 minutes by default) to another worker. A crash, a
  deploy or a slow task all produce a second run.
- **So the effect is keyed, not repeated.** Writing a row uses the business key and a unique constraint
  (`INSERT ... ON CONFLICT DO NOTHING`), changing a state is an `UPDATE ... WHERE <expected state>` whose
  affected-row count says whether this run won, and a call to an external system carries an idempotency key
  derived from the task's input, not a fresh UUID.
- **Every task declares a `timeout` below the broker's `idle_timeout`.** A task still running when the
  message becomes reclaimable is delivered again while the first run continues: two concurrent runs of the
  same message. The timeout raises `TimeoutError` in the task; a sync function cannot be interrupted, which
  is one more reason tasks are `async def` (§5).

```python
@broker.task(task_name='orders.send_receipt', timeout=60)
async def send_receipt(order_id: str) -> None: ...
```

- **`ack_type` per task only with a reason.** `when_received` is acceptable only for best-effort work whose
  loss is harmless; it trades duplicates for losses.

## 2. The message is a public contract

- **Name every task explicitly** with `task_name='<module>.<verb_phrase>'`. The default name is the import
  path of the function, so moving or renaming it strands every message already queued under the old name.
  Renaming a task is a two-step deploy: register the new name, drain the queue, then remove the old one.
- **Arguments are identifiers and small primitives, passed by keyword** (`order_id='...'`): never an ORM
  entity, a session, a `Request`, a client or a Pydantic DTO. The message is serialised into Redis and read
  by another process, possibly running a newer version of the code; the task loads current state itself.
- **Changing a task's signature is a contract change.** Messages already queued carry the old arguments: add
  new parameters with defaults, and remove one only after the queue has drained.
- **No secrets and no personal data in arguments.** They sit in Redis and appear in worker logs and
  results.

## 3. Enqueue only what will be committed

The request's transaction commits when the request handler returns, and a task enqueued from a service runs
**before** that commit is guaranteed. It can find no row (not committed yet) or act on one that is then rolled
back.

- **Enqueue after the commit**, from the edge, when losing the task on a failed enqueue is acceptable.
- **Use a transactional outbox** when it is not: write the intent to an outbox table in the same transaction,
  and let a relay enqueue it. This is the only way to make "commit and enqueue" atomic.
- **Never enqueue from a repository**, and never `await task.wait_result()` inside a request: it blocks the
  request on a worker and turns a background task into a slow, fragile RPC.

## 4. A task is an entry point, not a place for business logic

- **`tasks.py` sits at the same level as the controller.** It translates the message into a call to the
  domain's service, built through the module's own composition (`dependencies.py`), and nothing else. The
  business rule lives in the service, where it is tested without a broker.
- **Tasks live in their module** (`app/modules/<domain>/tasks.py`) and only enqueue tasks of their own
  module. Another module asks for work through that module's service, never by importing its tasks.
- **The worker owns its own resources.** It never runs the FastAPI lifespan, so it has no `AppState` and no
  engines. Create them in a `TaskiqEvents.WORKER_STARTUP` handler on the broker, store them on the
  `TaskiqState`, dispose them in `WORKER_SHUTDOWN`, and reach them from a task through
  `Annotated[Context, TaskiqDepends()]`. Build engines with the core's `build_engine`; a task never builds
  its own connection string.
- **The session follows the same rules as a request's:** one per task run, committed when the run
  succeeds and rolled back when it raises. A task is a unit of work.

## 5. Async, concurrency and capacity

- **Tasks are `async def`** and never block the loop (`async-ops.md` §1). A sync task runs in the worker's
  thread pool, and a timeout cannot stop it.
- **Size the worker deliberately.** `--workers` processes (default 2), each running up to
  `--max-async-tasks` tasks. Each process holds its own database pools, so worker processes count in the
  connection budget exactly like API processes.
- **Long work is split, not stretched.** A task that cannot finish well within its timeout is a batch:
  enqueue one task per item (or per page) instead of one task that walks everything.

## 6. Retries are opt-in and narrow

- **Retry only transient failures**: a timeout or a 503 from a dependency, never a validation error or a
  domain exception that will fail the same way again. Retrying requires idempotency (§1).
- **Use `SmartRetryMiddleware`** on the broker (exponential backoff with jitter), enabled per task with the
  `retry_on_error=True` label and bounded with `max_retries` and `types_of_exceptions`. A blanket retry on
  `Exception` re-runs bugs.
- **A task that exhausts its retries is logged as an actionable `ERROR`** with its task id and identifiers,
  so a human can replay it. Silent drops are not an option.

## 7. Results are short-lived and small

- **Most tasks return `None`.** The result backend stores a return value under the task id, and results
  expire (`result_ex_time` on the backend): it is a short-lived status channel, not storage. Anything that
  must survive belongs in the database.
- **Never return large payloads or personal data**; return an identifier the caller can look up.

## 8. Multi-tenancy

- **The tenant travels in the message.** The request's tenant context is a `ContextVar` of the API process
  and does not cross into the worker: a task that touches a tenant's data receives the tenant explicitly
  (its `codename`), resolves it against the configured `TENANTS` and opens its session on that tenant's
  engine.
- **A job over every tenant enqueues one task per tenant**, so one tenant failing does not stop the others
  and each run is retried on its own (`multi-tenant.md` §6).

## 9. Scheduled tasks

- **Periodic work uses `TaskiqScheduler`** with `LabelScheduleSource` and a `schedule=[{'cron': ...}]` label
  on the task, run as its own process (`taskiq scheduler <module>:scheduler`).
- **Run exactly one scheduler.** The scheduler only sends messages; two instances send every scheduled task
  twice. Scale workers, never the scheduler.

## 10. Testing

- **Test the logic in the service**, as for any module. The task itself is thin (§4).
- **A decorated task is still callable in-process:** `await send_receipt(order_id=...)` runs the function
  directly, without a broker or a worker. Use it to test the task's translation into the service call.
- **Code that enqueues is tested by replacing `.kiq`** on the task with a mock and asserting the arguments,
  never by running Redis and a worker inside the unit suite.
