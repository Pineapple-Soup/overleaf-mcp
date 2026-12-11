"""Render PDF pages and project images so Claude can look at them.

Uses PDFium (pypdfium2) and Pillow, which ship prebuilt wheels for macOS, Windows and Linux,
so no system tools are needed.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


class RenderError(RuntimeError):
    pass


@dataclass
class Rendered:
    data: bytes
    format: str          # "png" or "jpeg"
    width: int
    height: int
    page: int | None = None
    pages: int | None = None


def _encode(img, max_width: int) -> Rendered:
    from PIL import Image

    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)), Image.LANCZOS)
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, "white")
        background.paste(img, mask=img.convert("RGBA").split()[-1])
        img = background
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    data, fmt = buf.getvalue(), "png"
    if len(data) > 900_000:  # photos: JPEG is far smaller and still legible
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        data, fmt = buf.getvalue(), "jpeg"
    return Rendered(data, fmt, img.width, img.height)


def render_pdf_page(pdf: Path, page: int = 1, max_width: int = 1400) -> Rendered:
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(str(pdf))
    except pdfium.PdfiumError as exc:
        raise RenderError(f"Could not open {pdf.name} as a PDF: {exc}") from None
    try:
        total = len(doc)
        if not 1 <= page <= total:
            raise RenderError(f"page must be between 1 and {total}")
        pg = doc[page - 1]
        scale = min(3.0, max_width / max(pg.get_width(), 1))
        img = pg.render(scale=scale).to_pil()
        out = _encode(img, max_width)
        out.page, out.pages = page, total
        return out
    finally:
        doc.close()


def render_image(path: Path, max_width: int = 1400) -> Rendered:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(path) as img:
            img.load()
            return _encode(img, max_width)
    except UnidentifiedImageError:
        raise RenderError(f"{path.name} is not a readable image") from None
