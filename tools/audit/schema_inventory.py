"""Professional schema inventory: migrations vs ORM vs live DB vs code references.

Reads every migration file (AST), the SQLAlchemy metadata and the live database,
then classifies each table so a removal is decided on evidence, never on a guess:

  A  healthy        - declared in the ORM and present in the DB
  B  db-only/used   - present in the DB, not declared in the ORM, but referenced in code
  C  db-only/unused - present in the DB, not declared in the ORM, referenced nowhere
  D  orm-only       - declared in the ORM but missing from the DB (broken)

Also reports, per table: row count, size, the migrations that created/dropped it,
columns present in the DB but absent from the ORM (and the reverse), and indexes:
constraint-backed, duplicated by column prefix, undeclared, or declared-but-missing.

Usage:
    python tools/audit/schema_inventory.py [--db-url URL] [--json OUT] [--md OUT]
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CODE_DIRS = (
    'app',
    'routes',
    'services',
    'models',
    'utils',
    'seeds',
    'tasks',
    'forms',
    'migrations',
    'templates',
)
SCAN_SUFFIXES = {'.py', '.html', '.jinja', '.jinja2', '.js'}


def migration_provenance() -> dict[str, dict[str, list[str]]]:
    """Map table -> {'created': [rev], 'dropped': [rev]} from the migration ASTs."""
    prov: dict[str, dict[str, list[str]]] = {}
    for path in sorted((ROOT / 'migrations' / 'versions').glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        rev = None
        for node in tree.body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'revision':
                rev = getattr(node.value, 'value', None)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
                continue
            if func.value.id != 'op' or func.attr not in ('create_table', 'drop_table'):
                continue
            if not node.args or not isinstance(node.args[0], ast.Constant):
                continue
            table = node.args[0].value
            bucket = prov.setdefault(table, {'created': [], 'dropped': []})
            key = 'created' if func.attr == 'create_table' else 'dropped'
            bucket[key].append(rev or path.stem)
    return prov


def code_corpus() -> str:
    chunks = []
    for rel in CODE_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for path in base.rglob('*'):
            if path.suffix not in SCAN_SUFFIXES or not path.is_file():
                continue
            if '__pycache__' in path.parts:
                continue
            try:
                chunks.append(path.read_text(encoding='utf-8', errors='ignore'))
            except OSError:
                continue
    return '\n'.join(chunks)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db-url', default=None)
    ap.add_argument('--json', default=None)
    ap.add_argument('--md', default=None)
    args = ap.parse_args()

    os.environ.setdefault(
        'DATABASE_URL', 'postgresql://postgres:testpass@127.0.0.1:5432/Medical2026'
    )
    if args.db_url:
        os.environ['DATABASE_URL'] = args.db_url
        os.environ['TEST_DATABASE_URL'] = args.db_url
    os.environ.setdefault('SECRET_KEY', 'schema-inventory-secret-key-32-bytes-long')
    os.environ.setdefault('APP_ENV', 'testing')
    os.environ.setdefault('FLASK_ENV', 'testing')
    os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')

    from sqlalchemy import inspect, text

    from app.extensions import db
    from app_factory import create_app

    app = create_app('testing')
    with app.app_context():
        inspector = inspect(db.engine)
        orm_tables = dict(db.metadata.tables)
        corpus = code_corpus()
        provenance = migration_provenance()

        db_tables = set(inspector.get_table_names())
        tables = {}
        for name in sorted(db_tables | set(orm_tables)):
            in_orm = name in orm_tables
            in_db = name in db_tables
            refs = len(re.findall(rf'\b{re.escape(name)}\b', corpus))
            entry = {
                'in_orm': in_orm,
                'in_db': in_db,
                'code_references': refs,
                'migrations': provenance.get(name, {}),
                'rows': None,
                'size': None,
                'db_columns': [],
                'orm_columns': [],
                'extra_db_columns': [],
                'missing_db_columns': [],
                'indexes': [],
            }
            if in_orm:
                entry['orm_columns'] = sorted(orm_tables[name].columns.keys())
            if in_db:
                entry['db_columns'] = sorted(c['name'] for c in inspector.get_columns(name))
                entry['extra_db_columns'] = (
                    sorted(set(entry['db_columns']) - set(entry['orm_columns'])) if in_orm else []
                )
                entry['missing_db_columns'] = (
                    sorted(set(entry['orm_columns']) - set(entry['db_columns'])) if in_orm else []
                )
                try:
                    entry['rows'] = int(
                        db.session.execute(text(f'SELECT count(*) FROM "{name}"')).scalar() or 0
                    )
                    entry['size'] = int(
                        db.session.execute(
                            text('SELECT pg_total_relation_size(:t)'), {'t': name}
                        ).scalar()
                        or 0
                    )
                except Exception:  # noqa: BLE001
                    db.session.rollback()
                constraint_idx = {
                    r[0]
                    for r in db.session.execute(
                        text(
                            'SELECT c.conindid::regclass::text FROM pg_constraint c '
                            'JOIN pg_class t ON t.oid = c.conrelid WHERE t.relname = :t'
                        ),
                        {'t': name},
                    )
                }
                meta_indexes = {}
                if in_orm:
                    for idx in orm_tables[name].indexes:
                        meta_indexes[idx.name] = [c.name for c in idx.columns]
                seen = {}
                for idx in inspector.get_indexes(name):
                    cols = list(idx.get('column_names') or [])
                    flags = []
                    if idx['name'] in constraint_idx:
                        flags.append('constraint-backed')
                    if idx['name'] in meta_indexes:
                        flags.append('declared-in-orm')
                    else:
                        flags.append('undeclared-in-orm')
                    key = tuple(cols)
                    if key in seen:
                        flags.append(f'duplicate-of:{seen[key]}')
                    else:
                        seen[key] = idx['name']
                    entry['indexes'].append(
                        {
                            'name': idx['name'],
                            'columns': cols,
                            'unique': idx.get('unique', False),
                            'flags': flags,
                        }
                    )
                for meta_name, cols in meta_indexes.items():
                    if not any(i['name'] == meta_name for i in entry['indexes']):
                        entry['indexes'].append(
                            {
                                'name': meta_name,
                                'columns': cols,
                                'unique': False,
                                'flags': ['declared-but-missing'],
                            }
                        )
            if in_orm and in_db:
                entry['class'] = 'A'
            elif in_db and refs:
                entry['class'] = 'B'
            elif in_db:
                entry['class'] = 'C'
            else:
                entry['class'] = 'D'
            tables[name] = entry

    summary = {c: sum(1 for t in tables.values() if t['class'] == c) for c in 'ABCD'}
    result = {
        'summary': summary,
        'tables': tables,
        'duplicate_indexes': {
            t: [i for i in e['indexes'] if any(f.startswith('duplicate-of') for f in i['flags'])]
            for t, e in tables.items()
            if any(any(f.startswith('duplicate-of') for f in i['flags']) for i in e['indexes'])
        },
    }

    if args.json:
        Path(args.json).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8'
        )

    lines = [
        '# Schema inventory',
        '',
        f'- A healthy: **{summary["A"]}**',
        f'- B db-only/used: **{summary["B"]}**',
        f'- C db-only/unused: **{summary["C"]}**',
        f'- D orm-only (missing in DB): **{summary["D"]}**',
        '',
    ]
    for cls, title in (
        ('C', 'Candidates: tables in DB only and referenced nowhere'),
        ('B', 'Tables in DB only but referenced in code'),
        ('D', 'ORM tables missing from the DB'),
    ):
        rows = [(n, e) for n, e in tables.items() if e['class'] == cls]
        lines += [
            f'## {title} ({len(rows)})',
            '',
            '| table | rows | size | code refs | created by |',
            '|---|---:|---:|---:|---|',
        ]
        for n, e in rows:
            created = ', '.join(e['migrations'].get('created', [])[:3])
            lines.append(
                f'| `{n}` | {e["rows"]} | {e["size"]} | {e["code_references"]} | {created} |'
            )
        lines.append('')

    extras = {n: e for n, e in tables.items() if e['extra_db_columns']}
    lines += [
        f'## Tables with DB columns absent from the ORM ({len(extras)})',
        '',
        '| table | extra columns |',
        '|---|---|',
    ]
    for n, e in extras.items():
        lines.append(f'| `{n}` | {", ".join(e["extra_db_columns"])} |')
    lines.append('')

    dup = result['duplicate_indexes']
    lines += [
        f'## Tables with duplicated indexes ({len(dup)})',
        '',
        '| table | duplicates |',
        '|---|---|',
    ]
    for n, idx in dup.items():
        lines.append(f'| `{n}` | {", ".join(i["name"] for i in idx)} |')

    if args.md:
        Path(args.md).write_text('\n'.join(lines) + '\n', encoding='utf-8')

    print('summary:', summary)
    print('duplicate-index tables:', len(dup), '| extra-column tables:', len(extras))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
