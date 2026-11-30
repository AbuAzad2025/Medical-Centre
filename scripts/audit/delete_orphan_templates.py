"""Delete legacy templates confirmed unreferenced by routes/tests/other templates."""

import json
from pathlib import Path

with open('docs/PAGE_AUDIT/module_reports_audit.json', encoding='utf-8') as fh:
    data = json.load(fh)

deleted = []
for entry in data['findings']['orphan_templates']:
    path = Path('templates') / entry['template']
    if path.exists():
        path.unlink()
        deleted.append(str(path))

print('deleted', len(deleted))
for name in deleted:
    print(' ', name)
