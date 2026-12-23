"""Per-document process. Geometry, scores and suggested names stay in private memory."""
import json
import os
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

import pymupdf as pdf
from .localocr import create, offline, read_page
from .visual import detect_shapes, VISUAL_RULES
from .matching import detect, match_rows, merge, native_rows, needs_ocr, normalize


class Session:
    def __init__(self):
        self.cache = {}
        self.model = None
        self.shapes = {}
        self.native = {}
        self.require_image = {}
        self.doc = None

    def page(self, page, mode, keywords, enabled, report, name_mode="precise", candidates=None):
        rows, regions = [], []
        if mode != "ocr":
            try:
                if page.number not in self.native:
                    rows = native_rows(page)
                    self.native[page.number] = zlib.compress(json.dumps(rows,ensure_ascii=False).encode(),2)
                else:
                    rows = json.loads(zlib.decompress(self.native[page.number]))
            except Exception:
                if mode == "text":
                    raise
                self.require_image[page.number] = True
            regions = detect(page, keywords, enabled, rows, name_mode=name_mode,candidates=candidates)
        source = "文字" if rows else "无文字"
        if mode == "auto" and page.number not in self.require_image:
            try:
                self.require_image[page.number] = needs_ocr(page, rows, [], regions)
            except Exception:
                self.require_image[page.number] = True
        missing_script = (any("\u3400" <= c <= "\u9fff" for word in keywords for c in word)
                          and not any("\u3400" <= c <= "\u9fff" for row in rows for token,_ in row for c in token))
        if mode == "ocr" or (mode == "auto" and (self.require_image[page.number]
                or page.number in self.cache or missing_script or (keywords and len(rows)<2))):
            hit = page.number in self.cache
            if not hit:
                try:
                    if self.model is None:
                        report("加载本地模型")
                        self.model = create()
                    report("OCR · " + self.model.legal_device.upper())
                    ocr_rows = read_page(self.model, page)
                except Exception:
                    if self.model is not None and self.model.legal_device=="cpu":
                        raise
                    report("GPU 不可用，切换 CPU")
                    self.model = None
                    self.model = create("cpu")
                    ocr_rows = read_page(self.model, page)
                self.cache[page.number] = zlib.compress(json.dumps(ocr_rows, ensure_ascii=False).encode(), 2)
            else:
                ocr_rows = json.loads(zlib.decompress(self.cache[page.number]))
            regions = merge(regions, match_rows(page, ocr_rows, keywords, enabled, ocr=True,
                            name_mode=name_mode,candidates=candidates))
            source = ("混合" if rows else "OCR") + ("·缓存" if hit else "")
            source += "·" + self.model.legal_device.upper()
            if not ocr_rows:
                source += "·未读出"
        if any(k in enabled for k in VISUAL_RULES):
            if page.number not in self.shapes:
                report("检测图形")
                self.shapes[page.number] = detect_shapes(page)
            regions.extend(r for r in self.shapes[page.number] if r.label in enabled)
        # Collapse suffix hits that would otherwise sit behind a full company/case box.
        full = [pdf.Rect(r.box) for r in regions if r.label in ("公司全称", "案号")]
        return [r for r in regions if r.label != "关键词"
                or not any(b.contains(pdf.Rect(r.box)) for b in full)], source


    def run(self, req, send):
        path = req["path"]
        stat = os.stat(path)
        if [stat.st_size, stat.st_mtime_ns] != req["stamp"]:
            send("error", "源文件已更改，请重新打开。")
            return
        if self.doc is None:
            self.doc = pdf.open(path)
        if self.doc.name != path:
            raise ValueError("Document session mismatch")
        keywords = [k for k in map(normalize, req["keywords"]) if k]
        indices = [req["index"]] if "index" in req else range(len(self.doc))
        for i in indices:
            def report(stage):
                send("progress", i, stage)
            report("文字提取" if req["mode"] != "ocr" else "图像识别")
            candidates = set()
            regions, source = self.page(self.doc[i], req["mode"], keywords, req["enabled"], report,
                                        req.get("name_mode","precise"), candidates)
            if i % 8 == 7:
                pdf.TOOLS.store_shrink(75)
            payload = [(r.box, r.label, r.source, r.confidence,r.entity_score,r.entity_model) if "job" in req
                       else (r.box, r.label) for r in regions]
            if "job" in req:
                send("page",i,source,payload,sorted(candidates))
            else:
                send("page", i, source, payload)
        if "index" not in req:
            send("done")


def main():
    # Reserve a private output pipe. Suppress third party output before processing any data.
    pipe = os.fdopen(os.dup(1), "wb")
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)
    offline()
    session = Session()

    def send(*message):
        if "job" in req:
            message = (req["job"], *message)
        pipe.write(json.dumps(message).encode("ascii") + b"\n")
        pipe.flush()

    # The PDF handle and Paddle predictors belong exclusively to this one thread.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="LegalArchiveOCR") as executor:
        for raw in sys.stdin.buffer:
            req = json.loads(raw)
            try:
                executor.submit(session.run, req, send).result()
            except Exception:
                send("error", "识别失败，请检查本地模型和文档，或切换至 PDF 文字层识别。")
        if session.doc:
            executor.submit(session.doc.close).result()


if __name__ == "__main__":
    main()
