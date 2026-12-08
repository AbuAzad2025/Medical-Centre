"""pytest plugin: request-scoped repeated-SELECT measurement (N+1 probe).

Enable with::

    pytest -p n_plus_1_plugin <tests...>

Counts SELECT statements per dispatched HTTP request, grouped by their
normalized shape (SQLAlchemy already renders ORM values as bound parameters).
A shape executed many times inside one request is a real N+1 signal - unlike
counting per test, which also counts fixture and seeding work.

The report is written to ``n_plus_1_report.json`` and the worst offenders are
printed at the end of the session. Read-only: it listens to the engine and
wraps request dispatch, it never changes a query.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from flask import Flask, request
from sqlalchemy import event
from sqlalchemy.engine import Engine

_state = {'active': False, 'test': None, 'path': None}
_statements: list[str] = []
_stacks: dict[str, str] = {}
_results: dict[str, dict[str, Counter]] = {}
_result_stacks: dict[str, dict[str, dict[str, str]]] = {}

_ws = re.compile(r'\s+')


def _normalize(statement: str) -> str:
    return _ws.sub(' ', statement).strip()


@event.listens_for(Engine, 'before_cursor_execute')
def _count(conn, cursor, statement, parameters, context, executemany):  # noqa: ARG001
    if not _state['active']:
        return
    if not statement.lstrip().upper().startswith('SELECT'):
        return
    shape = _normalize(statement)
    _statements.append(shape)
    if shape not in _stacks:
        import traceback

        frames = [
            line
            for line in traceback.format_stack(limit=40)
            if 'n_plus_1_plugin' not in line and 'site-packages' not in line
        ]
        _stacks[shape] = ''.join(frames[-5:])


_original_dispatch = Flask.dispatch_request


def _dispatch(self, *args, **kwargs):
    _state['active'] = True
    _statements.clear()
    _stacks.clear()
    try:
        return _original_dispatch(self, *args, **kwargs)
    finally:
        _state['active'] = False
        if _state['test']:
            path = request.path if request else '?'
            _results.setdefault(_state['test'], {})[path] = Counter(_statements)
            _result_stacks.setdefault(_state['test'], {})[path] = dict(_stacks)


Flask.dispatch_request = _dispatch


def pytest_runtest_setup(item):
    _state['test'] = item.nodeid


def pytest_runtest_teardown(item, nextitem):
    _state['test'] = None


def pytest_sessionfinish(session, exitstatus):
    report = {}
    for test, requests in _results.items():
        for path, counter in requests.items():
            repeated = {shape: n for shape, n in counter.items() if n >= 5}
            if repeated:
                report.setdefault(test, {})[path] = dict(
                    sorted(repeated.items(), key=lambda kv: -kv[1])
                )
    Path('n_plus_1_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    flat = sorted(
        (
            (n, test, path, shape)
            for test, requests in report.items()
            for path, shapes in requests.items()
            for shape, n in shapes.items()
        ),
        reverse=True,
    )
    print(f'\n[N+1 probe] requests with repeated SELECTs: {len(flat)}')
    for n, test, path, shape in flat[:25]:
        print(f'  {n:3d}x  {path:42} {shape[:90]}')
        print(f'        in {test.split("::")[-1]}')
        stack = _result_stacks.get(test, {}).get(path, {}).get(shape)
        if stack:
            for line in stack.strip().splitlines():
                print(f'        {line.strip()}')
