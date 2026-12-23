"""Text extraction and geometry mapping shared by native and OCR recognition."""
from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata

import pymupdf as pdf


RULES = {
    "发票号码": r"(?:电子)?发票(?:号码|号|编号)[:#]?(?P<value>\d{20}|\d{8,12})(?!\d)",
    "法定代表人": r"(?:法定代表人|法人代表)[:：]?(?P<value>[\u3400-\u9fff·]{2,16}?)(?=职务|联系电话|身份证|电话|性别|住所|地址|系该|[^\u3400-\u9fff·]|$)",
    "企业住所": r"(?:企业住所|公司住所|注册地址|住所地?|经营场所)[:：]?(?P<value>[^,;。；]{3,100}?)(?=法定代表人|统一社会信用代码|联系电话|电话|邮编|[,;。；]|$)",
    "公司全称": r"(?:原告|被告|申请人|被申请人|上诉人|被上诉人|甲方|乙方|委托人|第三人|名称|诉|与)?(?P<company>[\u3400-\u9fffa-z0-9·&()]{2,60}?(?:股份有限公司|有限责任公司|有限公司|集团公司)(?:[\u3400-\u9fff]{1,12}分公司)?)",
    "案号": r"[(\[〔【](?:19|20)\d{2}[)\]〕】][\u3400-\u9fffa-z0-9]{1,20}?\d{1,12}号",
    "身份证号": r"(?<!\d)(?:\d{6}(?:19|20)\d{9}[\dx]|\d{15})(?!\d)",
    "手机号": r"(?<!\d)(?:(?:\+?86)-?)?1[3-9]\d-?\d{4}-?\d{4}(?!\d)",
    "银行卡号": r"(?<!\d)(?:\d-?){15,18}\d(?![\dx])",
    "电子邮箱": r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}",
    "统一社会信用代码": r"(?<![a-z0-9])[0-9a-hj-npqrtuwxy]{18}(?![a-z0-9])",
}
VISUAL_RULES = ("二维码", "印章")


@dataclass(frozen=True)
class Region:
    page: int
    box: tuple[float, float, float, float]
    label: str = "手动"


def normalize(s):
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).casefold()
                   if not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc")
                   and ch not in "\ufe0e\ufe0f")


def native_rows(page):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES & ~pdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    rows = []
    for b in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in b.get("lines", []):
            row = [(c["c"], c["bbox"]) for span in line["spans"] for c in span["chars"]
                   if normalize(c["c"])]
            if row:
                rows.append(row)
    return rows


def visual_rows(rows):
    """Reassemble horizontal runs painted in arbitrary PDF object order."""
    def middle(pair):
        return (pair[1][1] + pair[1][3]) / 2
    result = []
    for pair in sorted((p for line in rows for p in line), key=middle):
        box = pair[1]
        if not result or middle(pair) - middle(result[-1][0]) > .42 * (box[3] - box[1]):
            result.append([])
        result[-1].append(pair)
    for line in result:
        line.sort(key=lambda p: p[1][0])
        clean = []
        for token, box in line:
            # Simulated bold and duplicate OCR layers often paint the same glyph twice.
            if clean and token == clean[-1][0] and max(
                    abs(a-b) for a, b in zip(box, clean[-1][1])) < 1:
                continue
            clean.append((token, box))
        line[:] = clean
    return result


def needs_ocr(page, rows, keywords, matches):
    text = "".join(word for row in rows for word, _ in row)
    bad = sum(ch == "\ufffd" or unicodedata.category(ch) == "Co" for ch in text)
    # Large raster regions can contain additional text even next to a good text layer.
    area = page.rect.get_area()
    if any(pdf.Rect(i["bbox"]).get_area() >= area * .025 for i in page.get_image_info()):
        return True
    if len(text) < 4 or bad or any(not pdf.Rect(b).get_area() for row in rows for _, b in row):
        return True
    if keywords and (not any(r.label == "关键词" for r in matches)
                     or any(word not in normalize(text) for word in keywords)):
        return True
    return not matches and (len(text) < 16 or not any("\u3400" <= c <= "\u9fff" for c in text))


def match_rows(page, rows, keywords, enabled, *, ocr=False):
    chars, positions, spans = [], [], []
    for row, line in enumerate(rows):
        start = len(chars)
        for token, box in line:
            for ch in normalize(token):
                chars.append(ch)
                positions.append((row, box))
        if start < len(chars):
            spans.append((start, len(chars)))
    content = "".join(chars)
    found = {}

    def add(i, j, label):
        groups = defaultdict(pdf.Rect)
        for row, bbox in positions[i:j]:
            groups[row] |= pdf.Rect(bbox)
        for rect in groups.values():
            if rect.is_empty:
                continue
            pad = max(3, min(10, rect.height * .23)) if ocr else 2
            rect = ((rect * page.rotation_matrix) + (-pad, -pad, pad, pad)) & page.rect
            if not rect.is_empty:
                found.setdefault(tuple(rect), Region(page.number, tuple(rect), label))

    for word in dict.fromkeys(map(normalize, keywords)):
        if not word:
            continue
        i = content.find(word)
        while i >= 0:
            add(i, i + len(word), "关键词")
            i = content.find(word, i+1)
    for name, pattern in RULES.items():
        if name not in enabled:
            continue
        for index, (start, end) in enumerate(spans):
            limit = end
            if index+1 < len(spans) and content[start:end].rstrip(":").endswith(
                    ("发票号码", "法定代表人", "企业住所", "住所", "注册地址")) and "?P<value>" in pattern:
                limit = spans[index+1][1]
            if name in ("公司全称", "案号") and index + 1 < len(spans):
                after = content[end:spans[index+1][1]]
                if name == "案号" or (content[start:end].endswith(("有限", "股份", "有限责任", "有限公"))
                                     and after.startswith(("公司", "有限公司", "责任公司", "司"))):
                    limit = spans[index+1][1]
            for m in re.finditer(pattern, content[start:limit]):
                a, b = m.span(m.lastgroup or 0)
                if start + m.start() < end:
                    add(start+a, start+b, name)
    return list(found.values())


def merge(regions, additions):
    out = list(regions)
    for r in additions:
        b = pdf.Rect(r.box)
        for i, old in enumerate(out):
            if old.page != r.page or old.label != r.label:
                continue
            a = pdf.Rect(old.box)
            if (a & b).get_area() >= .7 * min(a.get_area(), b.get_area()):
                out[i] = Region(r.page, tuple(a | b), r.label)
                break
        else:
            out.append(r)
    return out


def detect(page, keywords, enabled, rows=None):
    if rows is None:
        rows = native_rows(page)
    visual = visual_rows(rows)
    matches = match_rows(page, visual, keywords, enabled)
    if rows != visual:
        # Preserve logical order for vertical writing, columns and line breaks.
        logical = match_rows(page, rows, keywords, enabled)
        matches = merge(matches, logical)
    return matches
