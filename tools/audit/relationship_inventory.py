"""Relationship and schema-constraint audit over the real ORM metadata + DB.

Imports every ``models/`` module, configures all mappers (which raises on a
broken relationship), then checks:

ORM level
  - every relationship target resolves;
  - every ``back_populates`` has its reverse, pointing back;
  - local/remote columns of each relationship exist;
  - every ForeignKey points at an existing table.column;
  - every FK column is the leading column of an index (or PK/unique);
  - lazy-loading profile, flagging collection relationships left on the
    default ``select`` strategy (the classic N+1 shape).

Database level (skipped when no DB is reachable)
  - ForeignKey constraints that are NOT VALID;
  - ``ON DELETE SET NULL`` on a NOT NULL column (the delete can only fail);
  - FK / referenced-column type mismatches;
  - duplicate FK constraints on the same columns;
  - ORM <-> DB ForeignKey parity (missing in DB / extra in DB).

Read-only. Exit code 1 when a relationship is broken, a FK target is missing,
or a DB-level relationship defect is found. Unindexed FK columns and N+1
candidates are reported but only fail with ``--strict-indexes``.

Usage:
    python tools/audit/relationship_inventory.py [--db-url URL] [--strict-indexes]
"""

from __future__ import annotations

import argparse
import importlib
import os
import pkgutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db-url', default='postgresql://postgres:testpass@127.0.0.1:5432/Medical2026')
    ap.add_argument('--strict-indexes', action='store_true')
    args = ap.parse_args()

    os.environ['DATABASE_URL'] = args.db_url
    os.environ['TEST_DATABASE_URL'] = args.db_url
    os.environ.setdefault('SECRET_KEY', 'relationship-audit-secret-key-32bytes!!')
    os.environ.setdefault('APP_ENV', 'testing')
    os.environ.setdefault('FLASK_ENV', 'testing')
    os.environ.setdefault('RLS_BYPASS_ALLOWED', '1')

    from app.extensions import db
    from app_factory import create_app

    app = create_app('testing')
    with app.app_context():
        import models

        import_failures = []
        for info in pkgutil.walk_packages(models.__path__, 'models.'):
            try:
                importlib.import_module(info.name)
            except Exception as exc:  # noqa: BLE001
                import_failures.append((info.name, repr(exc)))

        db.configure_mappers()

        mappers = list(db.Model.registry.mappers)
        relationship_count = 0
        problems = []
        lazy_profile = Counter()
        n_plus_1 = []
        for mapper in mappers:
            for rel in mapper.relationships:
                relationship_count += 1
                try:
                    target = rel.mapper
                except Exception as exc:  # noqa: BLE001
                    problems.append(f'{mapper.class_.__name__}.{rel.key}: unresolved ({exc})')
                    continue
                if rel.back_populates:
                    reverse = target.relationships.get(rel.back_populates)
                    if reverse is None:
                        problems.append(
                            f'{mapper.class_.__name__}.{rel.key}: back_populates '
                            f'{rel.back_populates!r} missing on {target.class_.__name__}'
                        )
                    elif reverse.back_populates != rel.key:
                        problems.append(
                            f'{mapper.class_.__name__}.{rel.key} <-> '
                            f'{target.class_.__name__}.{reverse.key}: back_populates mismatch'
                        )
                if any(local is None or remote is None for local, remote in rel.local_remote_pairs):
                    problems.append(f'{mapper.class_.__name__}.{rel.key}: null column pair')
                lazy = rel.lazy if isinstance(rel.lazy, str) else 'select'
                direction = rel.direction.name
                lazy_profile[(direction, lazy)] += 1
                if lazy == 'select' and direction in ('ONETOMANY', 'MANYTOMANY'):
                    n_plus_1.append(f'{mapper.class_.__name__}.{rel.key}')

        fk_count = 0
        missing_targets = []
        unindexed = []
        orm_fks = set()
        for table in db.metadata.tables.values():
            for fk in table.foreign_keys:
                fk_count += 1
                try:
                    if fk.column is None:
                        missing_targets.append(
                            f'{table.name}.{fk.parent.name} -> {fk.target_fullname}'
                        )
                        continue
                except Exception as exc:  # noqa: BLE001
                    missing_targets.append(
                        f'{table.name}.{fk.parent.name} -> {fk.target_fullname} ({exc})'
                    )
                    continue
                orm_fks.add((table.name, fk.parent.name, fk.column.table.name, fk.column.name))
                col = fk.parent
                indexed = (
                    col.primary_key
                    or col.unique
                    or any(
                        idx.columns and next(iter(idx.columns)).name == col.name
                        for idx in table.indexes
                    )
                )
                if not indexed:
                    unindexed.append(f'{table.name}.{col.name} -> {fk.target_fullname}')

        db_problems = []
        db_note = ''
        orm_tables = set(db.metadata.tables)
        try:
            from sqlalchemy import text

            def rows(sql: str):
                return db.session.execute(text(sql)).fetchall()

            for name, table in rows(
                'SELECT conname, conrelid::regclass::text FROM pg_constraint '
                "WHERE contype = 'f' AND NOT convalidated ORDER BY 1"
            ):
                db_problems.append(f'FK not validated: {table}.{name}')
            for name, table, column in rows(
                'SELECT c.conname, c.conrelid::regclass::text, a.attname '
                'FROM pg_constraint c '
                'JOIN unnest(c.conkey) AS k(attnum) ON true '
                'JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum '
                "WHERE c.contype = 'f' AND c.confdeltype = 'n' AND a.attnotnull ORDER BY 1"
            ):
                db_problems.append(
                    f'ON DELETE SET NULL on NOT NULL column: {table}.{column} ({name})'
                )
            for name, table, ref in rows(
                'SELECT c.conname, c.conrelid::regclass::text, c.confrelid::regclass::text '
                'FROM pg_constraint c '
                'JOIN unnest(c.conkey, c.confkey) AS k(attnum, fattnum) ON true '
                'JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum '
                'JOIN pg_attribute fa ON fa.attrelid = c.confrelid AND fa.attnum = k.fattnum '
                "WHERE c.contype = 'f' AND a.atttypid <> fa.atttypid ORDER BY 1"
            ):
                db_problems.append(f'FK type mismatch: {table} -> {ref} ({name})')
            for table, count in rows(
                "SELECT conrelid::regclass::text || ' ' || conkey::text || ' -> ' || "
                "confrelid::regclass::text || ' ' || confkey::text, count(*) "
                "FROM pg_constraint WHERE contype = 'f' GROUP BY 1 HAVING count(*) > 1"
            ):
                db_problems.append(f'duplicate FK constraint ({count}x): {table}')

            db_fks = set()
            for child, column, parent, parent_column in rows(
                'SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text, '
                'fa.attname FROM pg_constraint c '
                'JOIN unnest(c.conkey, c.confkey) AS k(attnum, fattnum) ON true '
                'JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum '
                'JOIN pg_attribute fa ON fa.attrelid = c.confrelid AND fa.attnum = k.fattnum '
                "WHERE c.contype = 'f'"
            ):
                db_fks.add((child, column, parent, parent_column))
            scoped = {fk for fk in db_fks if fk[0] in orm_tables}
            for fk in sorted(orm_fks - db_fks):
                db_problems.append(f'ORM FK missing from DB: {fk[0]}.{fk[1]} -> {fk[2]}.{fk[3]}')
            for fk in sorted(scoped - orm_fks):
                db_problems.append(f'DB FK missing from ORM: {fk[0]}.{fk[1]} -> {fk[2]}.{fk[3]}')
        except Exception as exc:  # noqa: BLE001
            db.session.rollback()
            db_note = f'database checks skipped: {exc}'

    print(f'import failures: {len(import_failures)}')
    for name, exc in import_failures:
        print(f'  {name}: {exc}')
    print(
        f'mappers: {len(mappers)} | relationships: {relationship_count} | foreign keys: {fk_count}'
    )
    print(f'relationship problems: {len(problems)}')
    for p in problems:
        print(f'  {p}')
    print(f'FK missing targets: {len(missing_targets)}')
    for p in missing_targets:
        print(f'  {p}')
    print(f'FK columns without a leading index: {len(unindexed)}')
    for p in unindexed:
        print(f'  {p}')
    print(f'lazy profile: {dict(sorted(lazy_profile.items()))}')
    print(f'collection relationships left on default lazy (N+1 candidates): {len(n_plus_1)}')
    for p in n_plus_1:
        print(f'  {p}')
    if db_note:
        print(db_note)
    else:
        print(f'database-level relationship problems: {len(db_problems)}')
        for p in db_problems:
            print(f'  {p}')

    failed = bool(import_failures or problems or missing_targets or db_problems)
    if args.strict_indexes and (unindexed or n_plus_1):
        failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
