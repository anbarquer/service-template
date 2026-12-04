#!/usr/bin/env python3
import typer

from app.commands.hello import app as hello_commands
from app.core.config import settings
from app.factory import ApplicationFactory

app = typer.Typer()
app.add_typer(hello_commands, name='hello')


def main() -> None:
    ApplicationFactory(app_settings=settings).configure_logging()
    app()


if __name__ == '__main__':
    main()
