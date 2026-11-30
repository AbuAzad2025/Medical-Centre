"""Add accessible names to icon-only buttons."""

import re
from pathlib import Path

BUTTON = re.compile(r'<button\b[^>]*\bclass="[^"]*\bbtn-close\b[^"]*"[^>]*>')
changed = []

for path in Path('templates').rglob('*.html'):
    text = path.read_text(encoding='utf-8')

    def add_label(match):
        tag = match.group(0)
        if 'aria-label=' in tag or 'title=' in tag:
            return tag
        return tag[:-1] + ' aria-label="{{ _(\'إغلاق\') }}">'

    fixed = BUTTON.sub(add_label, text)
    fixed = fixed.replace(
        '<button class="btn btn-sm btn-outline-danger" id="clearCart">',
        '<button class="btn btn-sm btn-outline-danger" id="clearCart" aria-label="{{ _(\'إفراغ السلة\') }}">',
    )
    if fixed != text:
        path.write_text(fixed, encoding='utf-8', newline='')
        changed.append(str(path))

for name in changed:
    print('patched', name)
