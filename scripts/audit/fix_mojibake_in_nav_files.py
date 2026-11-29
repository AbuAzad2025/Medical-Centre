"""Repair cp1252/C1-decoded Arabic text introduced while editing nav templates."""

import re
from pathlib import Path

ROOT = Path()
RUN = re.compile(r"[ØÙÛ][\u0080-\u02ff\u2000-\u206fA-Za-z0-9 /_+'\"}():,\-]*")


def decode_mojibake(raw: str) -> str | None:
    out = bytearray()
    for ch in raw:
        code = ord(ch)
        if 0x80 <= code <= 0x9F:
            out.append(code)
        else:
            try:
                out.extend(ch.encode('cp1252'))
            except UnicodeEncodeError:
                return None
    try:
        return bytes(out).decode('utf-8')
    except UnicodeDecodeError:
        return None


changed = []
for path in [*ROOT.glob('templates/**/*.html'), *ROOT.glob('app/shared/*.py')]:
    text = path.read_text(encoding='utf-8')

    def fix(match):
        decoded = decode_mojibake(match.group(0))
        if decoded and any('\u0600' <= ch <= '\u06ff' for ch in decoded):
            return decoded
        return match.group(0)

    repaired = RUN.sub(fix, text)
    if repaired != text:
        path.write_text(repaired, encoding='utf-8', newline='')
        changed.append(str(path))

for name in changed:
    print('repaired', name)
