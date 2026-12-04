import shutil
from pathlib import Path

# Cookiecutter runs this hook from inside the generated project.
PROJECT = Path.cwd()

OPTIONAL_PATHS = {
    'command_line_interface': (
        '{{ cookiecutter.command_line_interface|lower }}' != 'typer',
        ['manage.py', 'app/commands'],
    ),
    'open_source_license': (
        '{{ cookiecutter.open_source_license }}' == 'Not open source',
        ['LICENSE'],
    ),
    'use_multi_tenant': (
        '{{ cookiecutter.use_multi_tenant }}' != 'yes',
        [
            'app/core/tenancy.py',
            'app/core/context.py',
            'scripts/migrate_tenants.py',
            'tests/functional/test_tenant_gate.py',
            'tests/unit/test_migrate_tenants.py',
        ],
    ),
    'use_taskiq': (
        '{{ cookiecutter.use_taskiq }}' != 'yes',
        [
            'app/worker.py',
            '.claude/rules/taskiq-tasks.md',
            'kubernetes/dev/worker',
            'kubernetes/dev/monitor',
            'kubernetes/prod/worker',
        ],
    ),
    'use_kubernetes': (
        '{{ cookiecutter.use_kubernetes }}' != 'yes',
        ['kubernetes', 'PROPOSAL.md'],
    ),
    'use_sentry': (
        '{{ cookiecutter.use_sentry }}' != 'yes',
        ['app/core/sentry.py', 'tests/unit/test_sentry.py'],
    ),
}


def remove(relative: str) -> None:
    path = PROJECT / relative
    # Two options can remove the same path (kubernetes/ and its worker folders).
    if not path.exists():
        return
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


if __name__ == '__main__':
    for disabled, paths in OPTIONAL_PATHS.values():
        if disabled:
            for relative in paths:
                remove(relative)
