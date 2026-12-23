"""One private process per open document. Only geometry and counts go back to Qt."""
import json
import os
import sys

import pymupdf as pdf
from .localocr import create, offline, read_page
from .matching import detect, match_rows, merge, native_rows, needs_ocr, normalize


class Session:
    def __init__(self):
        self.cache = {}
        self.model = None

    def page(self, page, mode, keywords, enabled, report):
        rows, regions = [], []
        if mode != "ocr":
            try:
                rows = native_rows(page)
                regions = detect(page, keywords, enabled, rows)
            except Exception:
                if mode == "text":
                    raise
        source = "文字" if rows else "无文字"
        if mode == "ocr" or (mode == "auto" and needs_ocr(page, rows, keywords, regions)):
            hit = page.number in self.cache
            if not hit:
                if self.model is None:
                    report("加载本地模型")
                    self.model = create()
                report("OCR 识别")
                self.cache[page.number] = read_page(self.model, page)
            ocr_rows = self.cache[page.number]
            regions = merge(regions, match_rows(page, ocr_rows, keywords, enabled, ocr=True))
            source = ("混合" if rows else "OCR") + ("·缓存" if hit else "")
            if not ocr_rows:
                source += "·未读出"
        # Collapse suffix hits that would otherwise sit behind a full company/case box.
        full = [pdf.Rect(r.box) for r in regions if r.label in ("公司全称", "案号")]
        return [r for r in regions if r.label != "关键词"
                or not any(b.contains(pdf.Rect(r.box)) for b in full)], source


def main():
    # Reserve a private output pipe. Suppress third party output before processing any data.
    pipe = os.fdopen(os.dup(1), "wb")
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)
    offline()
    session = Session()

    def send(*message):
        pipe.write(json.dumps(message).encode("ascii") + b"\n")
        pipe.flush()

    for raw in sys.stdin.buffer:
        try:
            req = json.loads(raw)
            path = req["path"]
            stat = os.stat(path)
            if [stat.st_size, stat.st_mtime_ns] != req["stamp"]:
                send("error", "源文件已更改，请重新打开。")
                continue
            with pdf.open(path) as doc:
                keywords = [k for k in map(normalize, req["keywords"]) if k]
                for i, page in enumerate(doc):
                    def report(stage):
                        send("progress", i, stage)
                    report("文字提取" if req["mode"] != "ocr" else "图像识别")
                    regions, source = session.page(page, req["mode"], keywords, req["enabled"], report)
                    send("page", i, source, [(r.box, r.label) for r in regions])
                send("done")
        except Exception:
            send("error", "识别失败，请检查本地模型和文档，或切换至 PDF 文字层识别。")


if __name__ == "__main__":
    main()
