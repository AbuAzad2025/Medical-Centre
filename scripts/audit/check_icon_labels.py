import re
from pathlib import Path

count = 0
for path in Path('templates').rglob('*.html'):
    text = path.read_text(encoding='utf-8')
    for match in re.finditer(r'<button\b[^>]*\bclass="[^"]*\bbtn-close\b[^"]*"[^>]*>', text):
        tag = match.group(0)
        if 'aria-label=' not in tag and 'title=' not in tag:
            count += 1
            print(path, tag[:100])
print('remaining', count)
