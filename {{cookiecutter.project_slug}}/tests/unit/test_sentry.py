from unittest.mock import ANY, MagicMock

import pytest
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

from app.core.config import Settings
from app.core.sentry import init_sentry


def test_init_sentry_without_dsn_reports_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    init: MagicMock = MagicMock()
    monkeypatch.setattr(sentry_sdk, 'init', init)

    init_sentry(app_settings=Settings(_env_file=None))

    init.assert_not_called()


def test_init_sentry_with_dsn_tags_the_environment_and_release(monkeypatch: pytest.MonkeyPatch) -> None:
    init: MagicMock = MagicMock()
    monkeypatch.setattr(sentry_sdk, 'init', init)
    app_settings: Settings = Settings(
        _env_file=None,
        ENVIRONMENT='ci',
        API_VERSION='1.2.3',
        SENTRY_DSN='https://key@sentry.example.com/1',
        SENTRY_TRACES_SAMPLE_RATE=0.25,
    )

    init_sentry(app_settings=app_settings)

    init.assert_called_once_with(
        dsn='https://key@sentry.example.com/1',
        spotlight=None,
        environment='ci',
        release=f'{app_settings.PROJECT_NAME}@1.2.3',
        traces_sample_rate=0.25,
        integrations=ANY,
    )
    (logging_integration,) = init.call_args.kwargs['integrations']
    assert isinstance(logging_integration, LoggingIntegration)


def test_init_sentry_with_only_spotlight_reports_locally(monkeypatch: pytest.MonkeyPatch) -> None:
    init: MagicMock = MagicMock()
    monkeypatch.setattr(sentry_sdk, 'init', init)

    init_sentry(app_settings=Settings(_env_file=None, SENTRY_SPOTLIGHT='http://spotlight:8969/stream'))

    init.assert_called_once()
    assert init.call_args.kwargs['dsn'] is None
    assert init.call_args.kwargs['spotlight'] == 'http://spotlight:8969/stream'
