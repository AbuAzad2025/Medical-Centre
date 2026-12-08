"""Route <-> database integration audit.

Loads the live application and checks every registered route against the
database layer:

  1. drift between the live ``url_map`` and ``route_inventory.json``;
  2. route modules (``routes/**.py``) that own no registered endpoint;
  3. GET handlers that write to the database (commit/add/delete/flush);
  4. ``Model.attribute`` references in route modules whose attribute does not
     exist on the mapped class (a removed/renamed column is a 500 at runtime);
  5. raw SQL table names in route modules that do not exist in the database.

Read-only. Exit code 1 when a hard integration defect is found (3, 4 or 5).

Usage:
    python tools/audit/route_integration_audit.py [--db-url URL]
"""

from __future__ import annotations

import argparse
import ast
import inspect
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WRITE_METHODS = {'commit', 'flush', 'add', 'add_all', 'delete', 'merge', 'bulk_save_objects'}
IGNORED_ATTRS = {
    'query',
    'metadata',
    'registry',
    'table',
    '__table__',
    'id',
    'columns',
    'c',
    'mro',
    'objects',
}


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db-url', default='postgresql://postgres:testpass@127.0.0.1:5432/Medical2026')
    args = ap.parse_args()

    os.environ['DATABASE_URL'] = args.db_url
    os.environ['TEST_DATABASE_URL'] = args.db_url
    os.environ.setdefault('SECRET_KEY', 'route-audit-secret-key-32-bytes-long!!')
    os.environ.setdefault('APP_ENV', 'testing')
    os.environ.setdefault('FLASK_ENV', 'testing')
    os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')

    from sqlalchemy import inspect as sa_inspect

    from app.extensions import db
    from app_factory import create_app

    app = create_app('testing')

    rules = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint == 'static':
            continue
        view = app.view_functions[rule.endpoint]
        target = inspect.unwrap(view)
        try:
            source_file = inspect.getsourcefile(target)
            source_line = inspect.getsourcelines(target)[1]
        except (OSError, TypeError):
            source_file, source_line = None, None
        rules.append(
            {
                'endpoint': rule.endpoint,
                'path': str(rule),
                'methods': sorted((rule.methods or set()) - {'HEAD', 'OPTIONS'}),
                'module': target.__module__,
                'file': source_file,
                'line': source_line,
                'blueprint': rule.endpoint.split('.')[0],
            }
        )

    inventory = []
    inv_path = ROOT / 'route_inventory.json'
    if inv_path.exists():
        import json

        inventory = json.loads(inv_path.read_text(encoding='utf-8')).get('routes', [])
    inv_endpoints = {r['endpoint'] for r in inventory}
    live_endpoints = {r['endpoint'] for r in rules}
    missing_from_inventory = sorted(live_endpoints - inv_endpoints)
    stale_in_inventory = sorted(inv_endpoints - live_endpoints)

    route_files = [p for p in (ROOT / 'routes').rglob('*.py') if p.name != '__init__.py']
    modules_with_rules = {r['module'] for r in rules}
    route_sources = {
        p: p.read_text(encoding='utf-8', errors='ignore') for p in (ROOT / 'routes').rglob('*.py')
    }
    dead_route_files = []
    for p in route_files:
        if _module_name(p) in modules_with_rules:
            continue
        # A module with no endpoint of its own is fine when another route
        # module imports it (a helper such as routes/emergency/analytics.py).
        imported = any(
            re.search(rf'(?:from|import)\s+[\w.]*\b{re.escape(p.stem)}\b', src)
            for other, src in route_sources.items()
            if other != p
        )
        if not imported:
            dead_route_files.append(str(p.relative_to(ROOT)))

    # GET-only rules, grouped by source file
    get_sources: dict[str, set[int]] = defaultdict(set)
    for r in rules:
        if r['methods'] == ['GET'] and r['file'] and r['line']:
            get_sources[r['file']].add(r['line'])

    with app.app_context():
        models = {m.class_.__name__: m.class_ for m in db.Model.registry.mappers}
        db_tables = set(sa_inspect(db.engine).get_table_names())

    get_writes = []
    bad_attrs = []
    unknown_tables = defaultdict(set)

    for path in route_files:
        source = path.read_text(encoding='utf-8', errors='ignore')
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        rel = str(path.relative_to(ROOT))

        imported_models = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in models:
                        imported_models[alias.asname or alias.name] = models[alias.name]

        functions = {
            node.lineno: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
        }
        for line in get_sources.get(str(path), set()):
            fn = functions.get(line)
            if fn is None:
                continue
            for call in ast.walk(fn):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in WRITE_METHODS
                ):
                    get_writes.append(f'{rel}:{call.lineno} {fn.name}() -> .{call.func.attr}()')

        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in imported_models
            ):
                continue
            attr = node.attr
            if attr.startswith('__') or attr in IGNORED_ATTRS:
                continue
            model = imported_models[node.value.id]
            if hasattr(model, attr):
                continue
            bad_attrs.append(f'{rel}:{node.lineno} {node.value.id}.{attr}')

        for match in re.finditer(r"text\(\s*[fFrRbB]*['\"]([^'\"]{10,})['\"]", source, re.S):
            sql = match.group(1)
            for table in re.findall(
                r'\b(?:FROM|JOIN|INTO|UPDATE)\s+"?([a-z_][a-z0-9_]*)"?', sql, re.I
            ):
                if table.startswith('pg_') or table == 'information_schema':
                    continue  # PostgreSQL system catalogs
                if table not in db_tables:
                    unknown_tables[rel].add(table)

    # ---- frontend <-> backend: template url_for targets -------------------
    missing_template_endpoints: dict[str, set[str]] = defaultdict(set)
    templates_dir = ROOT / 'templates'
    for path in templates_dir.rglob('*'):
        if path.suffix not in {'.html', '.jinja', '.jinja2'}:
            continue
        source = path.read_text(encoding='utf-8', errors='ignore')
        for match in re.finditer(r"url_for\(\s*['\"]([A-Za-z0-9_.]+)['\"]", source):
            endpoint = match.group(1)
            if endpoint != 'static' and endpoint not in live_endpoints:
                missing_template_endpoints[endpoint].add(str(path.relative_to(ROOT)))

    # ---- frontend <-> backend: JS fetch/axios literals --------------------
    def rule_regex(path: str) -> re.Pattern:
        parts = ['[^/]+' if seg.startswith('<') else re.escape(seg) for seg in path.split('/')]
        return re.compile('^' + '/'.join(parts) + '/?$')

    rule_patterns = [(r['path'], rule_regex(r['path'])) for r in rules]
    js_literal_re = re.compile(
        r"(?:fetch|axios\.(?:get|post|put|patch|delete)|\.open)\(\s*[`'\"]([^`'\"]+)[`'\"]"
    )
    unmatched_js: dict[str, set[str]] = defaultdict(set)
    js_dir = ROOT / 'static' / 'js'
    for path in js_dir.rglob('*.js'):
        source = path.read_text(encoding='utf-8', errors='ignore')
        for match in js_literal_re.finditer(source):
            url = match.group(1)
            if '{{' in url or ('${' in url and url.count('/') < 2):
                continue
            url = re.sub(r'\$\{[^}]+\}', 'X', url)
            url = url.split('?')[0].split('#')[0]
            if not url.startswith('/') or url.startswith('//'):
                continue
            if any(pattern.match(url) for _, pattern in rule_patterns):
                continue
            if any(rule.startswith(url.rstrip('/')) for rule, _ in rule_patterns):
                continue
            unmatched_js[url].add(str(path.relative_to(ROOT)))

    print(f'rules registered: {len(rules)} | blueprints: {len({r["blueprint"] for r in rules})}')
    print(f'route inventory: {len(inventory)} entries')
    print(f'  live but missing from inventory: {len(missing_from_inventory)}')
    for e in missing_from_inventory[:15]:
        print(f'    {e}')
    print(f'  in inventory but no longer registered: {len(stale_in_inventory)}')
    for e in stale_in_inventory[:15]:
        print(f'    {e}')
    print(f'route modules with no registered endpoint: {len(dead_route_files)}')
    for e in dead_route_files:
        print(f'    {e}')
    print(f'GET handlers that write to the DB: {len(get_writes)}')
    for e in get_writes:
        print(f'    {e}')
    print(f'unknown Model.attribute references: {len(bad_attrs)}')
    for e in bad_attrs[:30]:
        print(f'    {e}')
    print(
        f'raw-SQL table names missing from the DB: {sum(len(v) for v in unknown_tables.values())}'
    )
    for rel, tables in unknown_tables.items():
        print(f'    {rel}: {sorted(tables)}')
    print(f'template url_for targets missing from the app: {len(missing_template_endpoints)}')
    for endpoint, files in sorted(missing_template_endpoints.items()):
        print(f'    {endpoint}: {sorted(files)[:3]}')
    print(f'JS API literals with no matching route: {len(unmatched_js)}')
    for url, files in sorted(unmatched_js.items()):
        print(f'    {url}: {sorted(files)[:3]}')

    failed = bool(get_writes or bad_attrs or unknown_tables or missing_template_endpoints)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
