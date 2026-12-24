"""All regions use displayed page coordinates in points, including page rotation."""
from collections import defaultdict
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import pymupdf as pdf
from .matching import RULES, Region, detect, normalize


def render(page, scale, regions=()):
    if page.rect.width * page.rect.height * scale**2 > 40_000_000:
        raise ValueError("单页渲染超过 4000 万像素，请降低缩放或使用较小页面。")
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=True)
    for region in regions:
        if region.page != page.number:
            continue
        rect = (pdf.Rect(region.box) & page.rect) * pdf.Matrix(scale, scale)
        if rect.is_empty or not pix.set_rect(rect.irect, (0, 0, 0)):
            raise ValueError("遮挡区域无效，请检查后重试。")
    return pix


def staging_path(target):
    if target.suffix.lower() != ".pdf" or ":" in target.name or target.is_reserved():
        raise ValueError("请选择新的 PDF 文件名。")
    if target.exists() or target.is_symlink():
        raise FileExistsError("文件已存在，请选择新文件名。")
    return target.with_name(f".legalarchive-{uuid4().hex}.part")


def publish(staged, target):
    # Both operations fail if the destination was created while we were rendering.
    if os.name == "nt":
        staged.rename(target)
    else:
        os.link(staged, target)
        staged.unlink()


def export(doc, target, regions, progress=lambda n: None):
    """Synchronous entry point for callers that already own a document."""
    target = Path(target)
    staged = staging_path(target)
    stream = staged.open("xb")
    try:
        with stream:
            rebuild(doc, stream, regions, progress)
        publish(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def rebuild(doc, stream, regions, progress, check=lambda: None):
    """Write only redacted pixels to a new PDF. Never copy a source object."""
    by_page = defaultdict(list)
    for r in regions:
        if not 0 <= r.page < len(doc):
            raise ValueError("页码超出范围。")
        by_page[r.page].append(r)
    with pdf.open() as out:
        for i, page in enumerate(doc):
            check()
            pix = render(page, 3, by_page[i])
            check()
            p = out.new_page(width=page.rect.width, height=page.rect.height)
            xref = p.insert_image(p.rect, pixmap=pix, keep_proportion=False)
            # Avoid retaining RGB buffers for the entire document until save.
            if out.xref_get_key(xref, "Filter")[0] == "null":
                out.update_stream(xref, pix.samples, compress=True)
            del pix
            if i % 8 == 7:
                pdf.TOOLS.store_shrink(75)
            progress(i + 1)
        check()
        # Stream to disk without a second in-memory copy of the entire file.
        # PyMuPDF treats a file with .name as a path and would reopen it on Windows.
        sink = SimpleNamespace(write=stream.write, seek=stream.seek, tell=stream.tell,
                               truncate=stream.truncate)
        out.save(sink, garbage=1, deflate=True)
