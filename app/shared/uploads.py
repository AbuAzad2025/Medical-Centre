"""Safe image upload handling for branding and other static assets.

An uploaded "logo" used to be written to ``static/uploads/branding`` under
whatever extension the client sent. ``static/`` is served from the application's
own origin, so a file named ``logo.html`` or ``logo.svg`` became stored XSS with
full access to the session cookie.

The extension is not trusted here. The bytes are decoded with Pillow, the real
format decides the stored extension, and anything Pillow refuses is rejected.
"""

from __future__ import annotations

import os
import secrets

from werkzeug.utils import secure_filename

_ALLOWED_FORMATS = {
    'PNG': '.png',
    'JPEG': '.jpg',
    'GIF': '.gif',
    'WEBP': '.webp',
}

# Logos are small; an image far larger than this is not a logo and would
# exhaust the decompression budget of the renderer that reads it later.
_MAX_LOGO_SIDE = 8192


def save_image_upload(file_storage, dest_dir: str, prefix: str) -> str | None:
    """Validate *file_storage* as an image and save it under *dest_dir*.

    Returns the stored filename, or ``None`` when the upload is absent or is
    not a decodable image. The caller decides how to react to ``None``.
    """
    if not file_storage or not file_storage.filename:
        return None

    # secure_filename is kept only for the human-readable stem; the stored
    # name is otherwise generated, so traversal cannot reach the path.
    stem = os.path.splitext(secure_filename(file_storage.filename) or 'image')[0][:40]
    stem = stem or 'image'

    try:
        from PIL import Image

        file_storage.stream.seek(0)
        with Image.open(file_storage.stream) as img:
            fmt = (img.format or '').upper()
            width, height = img.size
        file_storage.stream.seek(0)
    except Exception:
        return None

    if fmt not in _ALLOWED_FORMATS:
        return None
    if width <= 0 or height <= 0 or width > _MAX_LOGO_SIDE or height > _MAX_LOGO_SIDE:
        return None

    os.makedirs(dest_dir, exist_ok=True)
    filename = f'{prefix}_{stem}_{secrets.token_hex(4)}{_ALLOWED_FORMATS[fmt]}'
    file_storage.save(os.path.join(dest_dir, filename))
    return filename
