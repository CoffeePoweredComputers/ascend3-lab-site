"""A participant's confirmation, from an upload to a file under /data/docs.

What kind of file it is comes from its first bytes, never from its name or
the type the browser claimed. Images are re-encoded from their pixels, which
drops EXIF (device, timestamps, sometimes GPS). A PDF is kept as it came; it
is only ever sent back as a download, never shown in the page.
"""

from __future__ import annotations

import io
import os
import secrets

from PIL import Image, ImageOps

from compensation import config
from compensation.repo import Refused

MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 3000
# A decompression-bomb guard well above any real screenshot or phone photo.
Image.MAX_IMAGE_PIXELS = 40_000_000

MIME = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}
EXTENSION = {mime: ext for ext, mime in MIME.items()}
_SIGNATURES = ((b"%PDF-", "pdf"), (b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"))


def kind_of(data: bytes) -> str | None:
    return next((kind for signature, kind in _SIGNATURES if data.startswith(signature)), None)


def _clean_image(data: bytes, kind: str) -> bytes:
    fmt = "PNG" if kind == "png" else "JPEG"
    try:
        with Image.open(io.BytesIO(data), formats=[fmt]) as source:
            # Turn it the way its EXIF says before the EXIF is dropped.
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except Exception:  # Pillow raises many kinds; none of them is a usable image
        raise Refused("That image could not be read. Try saving it again, or upload a PDF.") from None
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    # A new image from the pixel data, on white: nothing from the original
    # file's metadata can ride along.
    clean = Image.new("RGB", image.size, "white")
    clean.paste(image, mask=image.getchannel("A"))
    out = io.BytesIO()
    clean.save(out, fmt, **({"quality": 90} if fmt == "JPEG" else {}))
    return out.getvalue()


def store(entry_id: int, data: bytes) -> tuple[str, str, int]:
    """Check and keep one upload. Returns (stored name, mime, size)."""
    if not data:
        raise Refused("Choose a file to upload.")
    if len(data) > MAX_BYTES:
        raise Refused(f"That file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    kind = kind_of(data)
    if not kind:
        raise Refused("Upload a PDF, PNG or JPEG.")
    if kind != "pdf":
        data = _clean_image(data, kind)
    directory = config.docs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    # Our own name: nothing the uploader typed reaches the file system.
    name = f"{entry_id}-{secrets.token_hex(16)}.{kind}"
    part = directory / (name + ".part")
    part.write_bytes(data)
    os.replace(part, directory / name)
    return name, MIME[kind], len(data)
