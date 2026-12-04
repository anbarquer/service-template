"""Code shared by more than one script under `scripts/`.

Every script here still runs standalone (`python scripts/<name>.py`, or
`python -m scripts.<name>` for one that needs `app.*` importable from a
container with no editable install — see `migrate_tenants.py`), so nothing
below may assume which of the two ways it was launched.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence

# Colour is for a person reading a terminal, so it goes away when the output is
# piped or when NO_COLOR asks it to. https://no-color.org
COLOUR = sys.stdout.isatty() and 'NO_COLOR' not in os.environ
COLOUR_ERR = sys.stderr.isatty() and 'NO_COLOR' not in os.environ

GREEN, RED, CYAN, DIM, BOLD = '32', '31', '36', '2', '1'
BOLD_RED = '1;31'


def paint(text: str, code: str, *, enabled: bool = COLOUR) -> str:
    return f'\033[{code}m{text}\033[0m' if enabled and code else text


def info(message: str) -> None:
    """Print a styled progress line to stdout — a script's default status update."""
    print(f'{paint("›", CYAN)} {message}')


def fail(message: str, *, hint: str | None = None, code: int = 1) -> int:
    """Print a styled failure to stderr and return the exit code to hand back."""
    print(f'{paint("✗", BOLD_RED, enabled=COLOUR_ERR)} {message}', file=sys.stderr)
    if hint is not None:
        print(paint(f'  {hint}', DIM, enabled=COLOUR_ERR), file=sys.stderr)
    return code


type Cell = tuple[str, str]


def table(headers: Sequence[str], rows: Sequence[Sequence[Cell]]) -> list[str]:
    """A header, a rule and one line per row; every cell is `(text, colour)`."""
    widths = [
        max(len(header), *(len(row[column][0]) for row in rows)) if rows else len(header)
        for column, header in enumerate(headers)
    ]

    def line(cells: Sequence[Cell]) -> str:
        painted = (
            paint(text, colour) + ' ' * (width - len(text)) for (text, colour), width in zip(cells, widths, strict=True)
        )
        return '  '.join(painted).rstrip()

    return [
        line([(header, BOLD) for header in headers]),
        paint('  '.join('─' * width for width in widths), DIM),
        *(line(row) for row in rows),
    ]
