from pathlib import Path

for path in Path('templates').rglob('*.html'):
    text = path.read_text(encoding='utf-8')
    if 'forms.csrf()' in text and 'macros/forms.html' not in text:
        print(path)
