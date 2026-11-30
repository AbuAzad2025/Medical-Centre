import json
from pathlib import Path

with open('docs/PAGE_AUDIT/module_reports_audit.json', encoding='utf-8') as fh:
    data = json.load(fh)

sources = [
    p
    for p in Path().rglob('*')
    if p.suffix in ('.py', '.html')
    and not any(part in ('.venv', 'docs', '__pycache__') for part in p.parts)
]
for entry in data['findings']['orphan_templates']:
    name = entry['template']
    needles = (f'templates/{name}', f"'{name}'", f'"{name}"', f'partials/{Path(name).name}')
    hits = []
    for src in sources:
        if src.as_posix() == f'templates/{name}':
            continue
        text = src.read_text(encoding='utf-8', errors='ignore')
        if any(needle in text for needle in needles):
            hits.append(str(src))
    print(name, '=>', hits[:8] if hits else 'NONE')
