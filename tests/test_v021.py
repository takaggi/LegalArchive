"""Synthetic cases only. Benchmarks print counts, timings and memory, never document text."""
import time
import os
import cv2
import numpy as np
import pymupdf as pdf
import psutil
from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest

from legalarchive.__main__ import Window, STYLE
from legalarchive.matching import detect
from legalarchive.visual import detect_shapes
from legalarchive.engine import export

QR = pdf.Rect(40, 226, 136, 322)
SEAL = pdf.Rect(298, 228, 386, 316)


def draw(page, n, shapes=True):
    for j, line in enumerate(["虚构示例有限公司", f"发票号码：{10000001+n}", "法定代表人：李示例",
                              "企业住所：示例市星河路九号"]):
        page.insert_text((40, 45+43*j), line, fontsize=19, fontname="china-s")
    if shapes:
        data = cv2.QRCodeEncoder_create().encode("TEST-ONLY")
        code = cv2.resize(data, (400,400), interpolation=cv2.INTER_NEAREST)
        page.insert_image(QR, stream=cv2.imencode(".png", code)[1].tobytes())
        page.draw_circle((342,272), 43, color=(.9,0,0), width=2)
        page.draw_circle((342,272), 22, color=(.9,0,0), width=2)
        page.insert_text((328,276), "样章", fontname="china-s", fontsize=14, color=(.9,0,0))


def generate(path, count=64):
    with pdf.open() as doc:
        for i in range(count):
            page = doc.new_page(width=460, height=360)
            if i % 4 < 2:
                draw(page, i, False)
            else:
                with pdf.open() as source:
                    src = source.new_page(width=460, height=360)
                    draw(src, i, i%8==2)
                    pix = src.get_pixmap(matrix=pdf.Matrix(2,2))
                    page.insert_image(page.rect, pixmap=pix)
                if i % 4 == 3:
                    page.insert_text((40, 338), "混合页面", fontsize=16, fontname="china-s")
            page.set_rotation((i//4 % 4)*90)
        doc.save(path, deflate=True)


def test_fields_and_objects(tmp_path):
    with pdf.open() as doc:
        page = doc.new_page(width=460, height=360)
        draw(page, 0)
        fields = ["发票号码", "企业住所", "法定代表人"]
        for angle in [0,90,180,270]:
            page.set_rotation(angle)
            marks = detect(page, [], fields)
            assert {r.label for r in marks} == set(fields)
            assert all((pdf.Rect(r.box)*page.derotation_matrix).x0 > 115 for r in marks)
            shapes = {r.label:r for r in detect_shapes(page)}
            assert shapes.keys() == {"印章","二维码"}
            for key, expected in (("二维码",QR), ("印章",SEAL)):
                assert pdf.Rect(shapes[key].box).contains(expected * page.rotation_matrix)
            target = tmp_path / f"out{angle}.pdf"
            export(doc,target,marks+list(shapes.values()))
            with pdf.open(target) as out:
                raw = pdf.Pixmap(out,out[0].get_images()[0][0])
                for box in (QR, SEAL):
                    clip = (box * page.rotation_matrix * pdf.Matrix(3,3)).irect
                    assert raw.color_count(clip=clip)==1 and raw.pixel(clip.x0,clip.y0)==(0,0,0)


def wait_for(condition, seconds=200):
    end = time.monotonic()+seconds
    while not condition():
        assert time.monotonic()<end
        QTest.qWait(15)


def test_early_cancel_and_deletion(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "cancel.pdf"
    generate(path, count=6)
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(w, "confirm", lambda: True)
    w.show()
    app.processEvents()
    try:
        w.load(str(path))
        w.mode.setCurrentIndex(1)
        for k,v in w.checks.items():
            v.setChecked(k == "发票号码")
        w.find.click()
        w.pause.click()
        wait_for(lambda:w.pause_start is not None or not w.busy)
        assert w.completed == 1 and len(w.regions)==1
        w.cancel.click()
        hit = w.regions[0]
        assert not w.busy and hit.page==0 and w.save.isEnabled()
        w.find.click()
        w.canvas.select(hit)
        w.delete_btn.click()
        wait_for(lambda:not w.busy)
        assert hit not in w.regions and len(w.regions)==3
        w.undo_btn.click()
        assert hit in w.regions and len(w.regions)==4
    finally:
        w.close()


def test_turned_bitmap(tmp_path):
    import json
    import subprocess
    import sys
    sample = tmp_path / "turned.pdf"
    expected = []
    with pdf.open() as doc, pdf.open() as source:
        p = source.new_page(width=480, height=240)
        p.insert_text((40,80),"原告：上海星河科技有限公司",fontname="china-s",fontsize=22)
        p.insert_text((40,140),"（2025）京0101民初123号",fontname="china-s",fontsize=20)
        for angle in (90,180,270):
            p.set_rotation(angle)
            pix = p.get_pixmap(matrix=pdf.Matrix(2,2))
            page=doc.new_page(width=p.rect.width,height=p.rect.height)
            page.insert_image(page.rect,pixmap=pix)
            expected.append(pdf.Rect(239,62,323,80)*p.rotation_matrix)
        doc.save(sample,deflate=True)
    stat=sample.stat()
    req=dict(path=str(sample), stamp=[stat.st_size,stat.st_mtime_ns], keywords=["有限公司"],
             mode="ocr", enabled=[])
    out=subprocess.run([sys.executable,"-E","-s","-m","legalarchive.worker"],
                       input=json.dumps(req).encode()+b"\n",capture_output=True,check=True,timeout=120)
    events=[json.loads(line) for line in out.stdout.splitlines()]
    pages=[e for e in events if e[0]=="page"]
    assert len(pages)==3
    for i, row in enumerate(pages):
        assert len(row[3])==1 and pdf.Rect(row[3][0][0]).contains(expected[i]), (i,row[3])


def test_benchmark64(tmp_path, monkeypatch):
    path = tmp_path/"mixed64.pdf"
    generate(path)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(w,"confirm", lambda:True)
    w.show()
    app.processEvents()
    w.load(str(path))
    assert len(w.doc)==64
    w.words.setPlainText("有限公司")
    ticks = []
    peak = [0,0]
    workers = {}
    timer = QTimer()
    def beat():
        ticks.append(time.monotonic())
        if w.worker and w.worker.processId() and len(ticks)%5 == 0:
            # Windows venv launches the actual interpreter as a child of a small redirector.
            root = psutil.Process(w.worker.processId())
            if len(workers)<2:
                workers.update({p.pid:p for p in [root]+root.children(recursive=True)})
            peak[0] = max(peak[0],psutil.Process(os.getpid()).memory_info().rss)
            peak[1] = max(peak[1],sum(p.memory_info().rss for p in workers.values()))
    timer.timeout.connect(beat)
    timer.start(50)
    try:
        start = time.monotonic()
        w.find.click()
        wait_for(lambda:w.completed>=2 or not w.busy)
        assert w.busy and w.next.isEnabled()
        w.next.click()
        assert w.index == 1
        w.pages.setCurrentRow(2)
        w.controls[4].click()
        w.scale(1.1)
        assert w.canvas.zoom == 1.1
        c = w.canvas
        def point(x,y):
            return c.mapFromScene(QPointF(x,y)*w.zoom)
        QTest.mousePress(c.viewport(),Qt.LeftButton,pos=point(162,222))
        QTest.mouseMove(c.viewport(),point(231,296))
        QTest.mouseRelease(c.viewport(),Qt.LeftButton,pos=point(231,296))
        manual = next(r for r in w.regions if r.label=="手动")
        w.pause.click()
        wait_for(lambda:w.pause_start or not w.busy)
        w.grab().save(".cache/ui021.png")
        n = w.completed
        QTest.qWait(300)
        assert w.completed == n and n < 64 and manual in w.regions
        w.pause.click()
        wait_for(lambda:not w.busy)
        cold = time.monotonic()-start
        assert len(w.stats)==64 and w.completed==64 and manual in w.regions
        assert all(any(r.page==i and r.label in ("关键词","公司全称") for r in w.regions) for i in range(64))
        assert len(ticks)>10 and peak[1] > 50*2**20
        delays = np.diff(ticks)
        print("cold_s",round(cold,2),"ticks",len(ticks),"max_gap_ms",round(1000*max(delays)),
              "p95_gap_ms",round(1000*np.percentile(delays,95)),"peak_rss_mib",[round(n/2**20) for n in peak],
              "ocr_pages",sum("OCR" in source or "混合" in source for source,_ in w.stats.values()), flush=True)
        w.undo_btn.click()
        assert manual not in w.regions and len({r.page for r in w.regions})==64
        w.words.setPlainText("虚构")
        start=time.monotonic()
        w.find.click()
        wait_for(lambda:not w.busy)
        print("warm_s",round(time.monotonic()-start,2),"cached",w.cached,flush=True)
        assert w.cached==32
        w.find.click()
        wait_for(lambda:w.completed>=3)
        w.cancel.click()
        n=w.completed
        snapshot=list(w.regions)
        QTest.qWait(250)
        assert not w.busy and 3<=n<64 and w.regions==snapshot and w.progress.value()==n
    finally:
        timer.stop()
        w.close()
