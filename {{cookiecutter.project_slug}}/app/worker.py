"""The Taskiq broker: the API enqueues through it, `make start` runs a worker consuming from it.

Tasks live next to the domain that owns them, in `app/modules/<domain>/tasks.py`,
and the worker discovers them from the filesystem.
"""

{% if cookiecutter.use_sentry == 'yes' -%}
from taskiq import TaskiqEvents, TaskiqState
{% endif -%}
from taskiq.middlewares.taskiq_admin_middleware import TaskiqAdminMiddleware
from taskiq_redis import RedisAsyncResultBackend, RedisStreamBroker

from app.core.config import settings
{%- if cookiecutter.use_sentry == 'yes' %}
from app.core.sentry import init_sentry
{%- endif %}

# Seconds a stored result survives; without a TTL every result stays in Redis forever.
_RESULT_TTL = 3_600
# Seconds before a crashed worker's reclaim lock frees itself; unset, it never does.
_RECLAIM_LOCK_TIMEOUT = 30

broker: RedisStreamBroker = RedisStreamBroker(
    url=settings.REDIS_URL,
    unacknowledged_lock_timeout=_RECLAIM_LOCK_TIMEOUT,
).with_result_backend(RedisAsyncResultBackend(redis_url=settings.REDIS_URL, result_ex_time=_RESULT_TTL))

{%- if cookiecutter.use_sentry == 'yes' %}


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _start_error_reporting(_state: TaskiqState) -> None:
    # Task failures reach Sentry as the ERROR logs taskiq writes for them.
    init_sentry(app_settings=settings)
{%- endif %}


if settings.TASKIQ_ADMIN_URL:
    # Reports every task's lifecycle to the taskiq-admin panel; failures only log a warning.
    broker.add_middlewares(
        TaskiqAdminMiddleware(
            url=settings.TASKIQ_ADMIN_URL,
            api_token=settings.TASKIQ_ADMIN_API_TOKEN.get_secret_value(),
            taskiq_broker_name=settings.PROJECT_NAME,
        )
    )
