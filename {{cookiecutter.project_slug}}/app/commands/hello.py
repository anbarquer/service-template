import typer

from app.commands import logger, measure, run_async

app = typer.Typer()


@app.command()
@measure
@run_async
async def say_hello(name: str = 'world') -> None:
    logger.info('Hello', extra={'greeted': name})
