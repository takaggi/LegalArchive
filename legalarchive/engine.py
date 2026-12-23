"""All regions use displayed page coordinates in points, including page rotation."""
from collections import defaultdict
from pathlib import Path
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


def export(doc, target, regions, progress=lambda n: None):
    """Build an image-only PDF. Never copy a source object or open an existing file for writing."""
    target = Path(target)
    if target.suffix.lower() != ".pdf" or ":" in target.name:
        raise ValueError("请选择新的 PDF 文件名。")
    by_page = defaultdict(list)
    for r in regions:
        if not 0 <= r.page < len(doc):
            raise ValueError("页码超出范围。")
        by_page[r.page].append(r)
    with pdf.open() as out:
        for i, page in enumerate(doc):
            pix = render(page, 3, by_page[i])
            p = out.new_page(width=page.rect.width, height=page.rect.height)
            xref = p.insert_image(p.rect, pixmap=pix, keep_proportion=False)
            # Avoid retaining RGB buffers for the entire document until save.
            if out.xref_get_key(xref, "Filter")[0] == "null":
                out.update_stream(xref, pix.samples, compress=True)
            del pix
            if i % 8 == 7:
                pdf.TOOLS.store_shrink(75)
            progress(i + 1)
        data = out.tobytes(garbage=4, deflate=True)
    with target.open("xb") as stream:
        stream.write(data)
