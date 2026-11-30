import json

with open('docs/PAGE_AUDIT/module_reports_audit.json', encoding='utf-8') as fh:
    data = json.load(fh)
for entry in data['findings']['orphan_templates']:
    print(json.dumps(entry, ensure_ascii=False)[:400])
