import json
from pathlib import Path

with open('docs/PAGE_AUDIT/module_reports_audit.json', encoding='utf-8') as fh:
    data = json.load(fh)
templates = '\n'.join(p.read_text(encoding='utf-8') for p in Path('templates').rglob('*.html'))
for route in data['findings']['orphan_routes']:
    endpoint = route['endpoint']
    print(('LINKED ' if endpoint in templates else 'MISSING'), endpoint)
