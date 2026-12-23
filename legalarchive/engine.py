"""All regions use displayed page coordinates in points, including page rotation."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

import pymupdf as pdf


RULES = {
    "身份证号": r"(?<!\d)(?:\d{6}(?:19|20)\d{9}[\dXx]|\d{15})(?!\d)",
    "手机号": r"(?<!\d)(?:(?:\+?86)-?)?1[3-9]\d-?\d{4}-?\d{4}(?!\d)",
    "银行卡号": r"(?<!\d)(?:\d-?){15,18}\d(?![\dx])",
    "电子邮箱": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
    "统一社会信用代码": r"(?<![A-Za-z0-9])[0-9A-HJ-NPQRTUWXYa-hj-npqrtuwxy]{18}(?![A-Za-z0-9])",
}


@dataclass(frozen=True)
class Region:
    page: int
    box: tuple[float, float, float, float]
    label: str = "手动"


def normalize(s):
    return "".join(unicodedata.normalize("NFKC", s).casefold().split())


def detect(page, keywords, enabled):
    text = []
    positions = []
    lines = (line for b in page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]
             for line in b.get("lines", []))
    spans = []
    for row, line in enumerate(lines):
        start = len(text)
        for span in line["spans"]:
            for c in span["chars"]:
                for ch in normalize(c["c"]):
                    text.append(ch)
                    positions.append((row, c["bbox"]))
        spans.append((start, len(text)))
    content = "".join(text)
    found = {}

    def add(i, j, label):
        groups = defaultdict(pdf.Rect)
        for row, bbox in positions[i:j]:
            groups[row] |= pdf.Rect(bbox)
        for rect in groups.values():
            rect = ((rect * page.rotation_matrix) + (-2, -2, 2, 2)) & page.rect
            if not rect.is_empty:
                found.setdefault(tuple(rect), Region(page.number, tuple(rect), label))

    for word in set(map(normalize, keywords)) - {""}:
        i = content.find(word)
        while i >= 0:
            add(i, i + len(word), "关键词")
            i = content.find(word, i + 1)
    for name, pattern in RULES.items():
        if name in enabled:
            for start, end in spans:
                for m in re.finditer(pattern, content[start:end]):
                    add(start + m.start(), start + m.end(), name)
    return list(found.values())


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
            p.insert_image(p.rect, pixmap=pix, keep_proportion=False)
            del pix
            progress(i + 1)
        data = out.tobytes(garbage=4, deflate=True)
    with target.open("xb") as stream:
        stream.write(data)
