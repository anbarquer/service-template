"""Repo-wide layering conformance that no linter can express.

The hole these close is the annotation-free variant, `session: object` stored and
never read: it reaches no forbidden module, so the whole gate passes it.
"""

import ast
import importlib
import inspect
from pathlib import Path

import pytest

_MODULES_ROOT = Path(__file__).resolve().parents[2] / 'app' / 'modules'


def _classes_named(suffix: str) -> list[tuple[str, type]]:
    layer = suffix.lower()
    found: list[tuple[str, type]] = []
    for path in sorted(_MODULES_ROOT.glob(f'*/{layer}.py')):
        module = importlib.import_module(f'app.modules.{path.parent.name}.{layer}')
        found.extend(
            (f'{path.parent.name}.{name}', obj)
            for name, obj in vars(module).items()
            if isinstance(obj, type) and obj.__module__ == module.__name__ and name.endswith(suffix)
        )
    return found


_SERVICES = _classes_named('Service')
_REPOSITORIES = _classes_named('Repository')


def _constructor_parameters(cls: type) -> dict[str, str]:
    return {
        name: str(parameter.annotation)
        for name, parameter in inspect.signature(cls.__init__).parameters.items()
        if name != 'self'
    }


def _seam_graph() -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for path in sorted(_MODULES_ROOT.glob('*/dependencies.py')):
        reached: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                imported = [node.module or '']
            elif isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            else:
                continue
            for name in imported:
                parts = name.split('.')
                if parts[:2] == ['app', 'modules'] and len(parts) >= 4 and parts[3] == 'dependencies':
                    reached.add(parts[2])
        graph[path.parent.name] = reached - {path.parent.name}
    return graph


def _find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    settled: set[str] = set()

    def walk(node: str, trail: list[str]) -> list[str] | None:
        if node in trail:
            return [*trail[trail.index(node) :], node]
        if node in settled:
            return None
        settled.add(node)
        for following in sorted(graph.get(node, ())):
            if found := walk(following, [*trail, node]):
                return found
        return None

    for start in sorted(graph):
        if found := walk(start, []):
            return found
    return None


def test_no_cycle_between_composition_seams() -> None:
    cycle = _find_cycle(_seam_graph())

    assert cycle is None, (
        'dependencies.py modules form a cycle: '
        f'{" -> ".join(cycle or ())}. '
        'The seam of the domain that is a leaf with respect to the other must not import back'
    )


@pytest.mark.parametrize('name, service', _SERVICES, ids=[name for name, _ in _SERVICES])
def test_no_service_constructor_accepts_a_session(name: str, service: type) -> None:
    parameters = _constructor_parameters(service)

    assert 'session' not in parameters, f'{name} takes a session; the repository is the only layer that holds one'
    offenders = {param: annotation for param, annotation in parameters.items() if 'Session' in annotation}
    assert not offenders, f'{name} takes a Session-typed parameter: {offenders}'


@pytest.mark.parametrize('name, repository', _REPOSITORIES, ids=[name for name, _ in _REPOSITORIES])
def test_every_repository_receives_its_session_by_constructor(name: str, repository: type) -> None:
    parameters = _constructor_parameters(repository)

    assert 'session' in parameters, f'{name} does not receive a session; it must never create its own'
