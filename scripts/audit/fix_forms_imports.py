from pathlib import Path

for path in [
    Path('templates/ai_imaging/index.html'),
    Path('templates/backup_restore/index.html'),
    Path('templates/biometric/status.html'),
    Path('templates/data_warehouse/dashboard.html'),
]:
    text = path.read_text(encoding='utf-8')
    if 'macros/forms.html' in text:
        continue
    lines = text.splitlines(keepends=True)
    insert_at = 1 if lines and lines[0].startswith('{% extends') else 0
    lines.insert(insert_at, "{% import 'macros/forms.html' as forms %}\n")
    path.write_text(''.join(lines), encoding='utf-8', newline='')
    print('patched', path)
