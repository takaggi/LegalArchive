"""No user files. Exercise exact text/bitmap offsets and explicit review of name suggestions."""
from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import QApplication,QListWidget,QPushButton
import pymupdf as pdf
from legalarchive.__main__ import Window,STYLE
from legalarchive.people import identify
from legalarchive.matching import detect,match_rows
from legalarchive.engine import export
from test_app import wait_scan


def test_roles_and_negative_contexts():
    negatives=["律师执业证。","律师或承办,","律师事务所。","代理人可以接","委托人保密义务。",
               "原告:海州信息有限公司","执业证","或承办","事务所","可以接","保密义务"]
    for mode in ["precise","recall"]:
        assert not any(identify(negatives,mode))
    assert not identify(["王明"])[0]
    assert identify(["王明"],"recall")[0]
    results=identify(["原告:王明","法定代表人:张建国","审判员","沈佳宁"])
    assert results[0][0].strong and results[1][0].representative
    assert results[3][0].start==0
    long_line="材料。"*76+"姓名:李明。"+"卷末"*18
    found=identify([long_line])[0]
    assert [(p.start,p.end) for p in found]==[(231,233)]


def test_offsets_and_two_independent_scores(tmp_path):
    with pdf.open() as d:
        page=d.new_page(width=370,height=200)
        page.insert_text((40,100),"姓名：李明",fontname="china-s",fontsize=20)
        boxes=[]
        for ch in page.get_text("rawdict")["blocks"][0]["lines"][0]["spans"][0]["chars"]:
            boxes.append((ch["c"],ch["bbox"],.71))
        for angle in (0,90,180,270):
            page.set_rotation(angle)
            real=detect(page,[],["人名"])[0]
            assert real.confidence is None and real.entity_score
            suggestions=set()
            hit=match_rows(page,[boxes],[],["人名"],ocr=True,candidates=suggestions)[0]
            assert hit.confidence==.71 and hit.entity_score==real.entity_score
            assert "71%" in hit.describe() and "人名证据分" in hit.describe()
            assert not suggestions
            for r in (real,hit):
                rect=pdf.Rect(r.box)*page.derotation_matrix
                assert rect.contains(pdf.Rect(100,84,140,100))
                assert rect.x0>92 and rect.x1<148
            path=tmp_path/f"out-{angle}.pdf"
            export(d,path,[real])
            with pdf.open(path) as out:
                raw=pdf.Pixmap(out,out[0].get_images()[0][0])
                clip=(pdf.Rect(100,84,140,100)*page.rotation_matrix*pdf.Matrix(3,3)).irect
                assert raw.color_count(clip=clip)==1 and raw.pixel(clip.x0,clip.y0)==(0,0,0)


def test_suggestion_confirmation(tmp_path,monkeypatch):
    path=tmp_path/"synthetic.pdf"
    with pdf.open() as d:
        for phrase in ("原告：王明","王明","律师事务所"):
            p=d.new_page(width=420,height=270)
            p.insert_text((38,100),phrase,fontname="china-s",fontsize=20)
        d.save(path)
    app=QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    w=Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(w,"confirm",lambda:True)
    w.show()
    app.processEvents()
    try:
        w.load(str(path))
        w.mode.setCurrentIndex(1)
        assert w.name_mode.currentData()=="precise"
        w.find.click()
        wait_scan(w)
        assert len(w.suggestions)==1 and w.review_names.isEnabled()
        assert [m.page for m in w.regions]==[0]
        first=w.regions.copy()
        w.canvas.select(first[0])
        w.grab().save(".cache/review023.png")
        QTimer.singleShot(10,lambda:app.activeModalWidget().reject())
        w.review_names.click()
        assert not w.busy and w.regions==first
        def confirm():
            dialog=app.activeModalWidget()
            items=dialog.findChild(QListWidget)
            ok=next(b for b in dialog.findChildren(QPushButton) if b.objectName()=="primary")
            if ok.isEnabled() or items.item(0).checkState()!=Qt.Unchecked:
                dialog.reject()
                return
            items.item(0).setCheckState(Qt.Checked)
            ok.click()
        QTimer.singleShot(10,confirm)
        w.review_names.click()
        wait_scan(w)
        assert {r.page for r in w.regions}=={0,1} and len(w.regions)==2
        assert any(r.label=="人名复查" for r in w.regions)
        w.undo_btn.click()
        assert w.regions==first
        w.close_file()
        assert not w.suggestions and not w.review_names.isEnabled() and w.worker is None
    finally:
        w.close()


def test_bitmap_scores_and_cached_second_pass(tmp_path,monkeypatch):
    path=tmp_path/"scan.pdf"
    with pdf.open() as origin,pdf.open() as scan:
        for i,phrase in enumerate(("原告：王明","王明")):
            p=origin.new_page(width=380,height=230)
            p.insert_text((40,80),phrase,fontname="china-s",fontsize=22)
            out=scan.new_page(width=380,height=230)
            out.insert_image(out.rect,pixmap=p.get_pixmap(matrix=pdf.Matrix(3,3)))
            out.set_rotation([90,270][i])
        scan.save(path,deflate=True)
    app=QApplication.instance() or QApplication([])
    w=Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    monkeypatch.setattr(w,"confirm",lambda:True)
    w.show()
    app.processEvents()
    try:
        w.load(str(path))
        for k,box in w.checks.items():
            box.setChecked(k=="人名")
        w.find.click()
        wait_scan(w)
        assert len(w.regions)==1 and len(w.suggestions)==1
        r=w.regions[0]
        assert r.entity_score and r.confidence and "PaddleOCR" in r.source
        assert (pdf.Rect(r.box)*w.doc[0].derotation_matrix).contains(pdf.Rect(108,62,148,80))
        w.canvas.select(r)
        assert "OCR 行转写" in w.info.text() and "人名证据" in w.info.text()
        w.grab().save(".cache/scan023.png")
        print("NER/OCR GPU pages",sum("GPU" in src for src,_ in w.stats.values()))
        w.scan(confirmed=sorted(w.suggestions))
        wait_scan(w)
        assert w.cached==2
        repeat=next(r for r in w.regions if r.label=="人名复查")
        assert repeat.page==1 and repeat.entity_score is None
        assert (pdf.Rect(repeat.box)*w.doc[1].derotation_matrix).contains(pdf.Rect(42,62,82,80))
    finally:
        w.close()
