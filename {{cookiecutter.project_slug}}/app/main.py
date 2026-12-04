{% if cookiecutter.use_sentry == 'yes' -%}
from app.core.config import settings
from app.core.sentry import init_sentry
{% endif -%}
from app.factory import create_app
{%- if cookiecutter.use_sentry == 'yes' %}

init_sentry(app_settings=settings)
{%- endif %}

app = create_app()
