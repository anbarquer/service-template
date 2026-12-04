"""Error reporting to Sentry, off unless `SENTRY_DSN` or `SENTRY_SPOTLIGHT` is set."""

import logging

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

from app.core.config import Settings


def init_sentry(*, app_settings: Settings) -> None:
    """Start reporting unhandled errors and ERROR logs to Sentry, Spotlight or both, when configured."""
    if not (app_settings.SENTRY_DSN or app_settings.SENTRY_SPOTLIGHT):
        return
    sentry_sdk.init(
        dsn=app_settings.SENTRY_DSN or None,
        spotlight=app_settings.SENTRY_SPOTLIGHT or None,
        environment=app_settings.ENVIRONMENT,
        release=f'{app_settings.PROJECT_NAME}@{app_settings.API_VERSION}',
        traces_sample_rate=app_settings.SENTRY_TRACES_SAMPLE_RATE,
        # SDK 3 no longer turns ERROR logs into events by default.
        integrations=[LoggingIntegration(event_level=logging.ERROR)],
    )
