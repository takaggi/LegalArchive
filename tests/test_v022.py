"""Regression tests with synthetic geometry and generated examples only."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
import pymupdf as pdf
from legalarchive.matching import Region, detect, match_rows, merge, needs_ocr
from legalarchive.visual import detect_shapes
from legalarchive.__main__ import Window, STYLE
from tools.bench71 import sample


def test_text_policy_and_geometry():
    d, _ = sample(1)
    with d:
        page = d[0]
        from legalarchive.matching import native_rows
        rows = native_rows(page)
        assert not needs_ocr(page, rows, ["随意缺失词"], [])
        assert any(r.label=="人名" for r in detect(page, [], ["人名"]))
        page.insert_text((38,400),"HIDDEN",render_mode=3)
        assert needs_ocr(page,native_rows(page),[],[])
        tokens = [[("姓名：",(20,50,74,70),.91), ("李",(90,50,110,70),.91),
                   ("明",(111,50,131,70),.91)]]
        person = match_rows(page,tokens,[],["人名"],ocr=True)[0]
        assert person.source=="PaddleOCR" and person.confidence==.91
        assert person.box[0]>80
        broad = Region(0,(5,10,470,300),"人名","PaddleOCR",.42)
        assert len(merge([person],[broad]))==2 and broad.large(page.rect)
        split = [[("合",(50,80,65,95)),("同",(300,80,315,95))]]
        marks = match_rows(page,split,["合同"],[])
        assert len(marks)==2 and all(r.box[2]-r.box[0]<22 for r in marks)


def test_fragmented_and_edge_stamps():
    for i in (0,1,2,5,8,11,16):
        d, truth = sample(i)
        with d:
            page = d[0]
            page.set_rotation(i%4*90)
            shapes = detect_shapes(page)
            for name, box in truth:
                if name in ("印章","手写签名","指纹","二维码"):
                    assert any(r.label==name and pdf.Rect(r.box).contains(box*page.rotation_matrix)
                               for r in shapes), (i,name)
            assert len([r for r in shapes if r.label=="印章"])<=1


def test_review_and_batch(tmp_path, monkeypatch):
    app=QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    f=tmp_path/"review.pdf"
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(f)
    w=Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    w.load(str(f))
    manual=Region(0,(45,60,86,100))
    big=Region(0,(20,125,570,465),"企业住所","PaddleOCR",.75)
    other=Region(1,(88,80,135,110),"企业住所","PDF 文字层")
    w.replace([manual,big,other])
    w.canvas.select(big)
    assert "75%" in w.info.text() and "大框" in w.info.text()
    w.filter.setCurrentText("大框待复核")
    assert list(w.canvas.items_map)==[big]
    w.grab().save(".cache/large022.png")
    w.filter.setCurrentText("企业住所")
    w.next_match.click()
    assert w.index==1
    monkeypatch.setattr(QMessageBox,"question",lambda *a: QMessageBox.No)
    w.batch.click()
    assert len(w.regions)==3
    monkeypatch.setattr(QMessageBox,"question",lambda *a: QMessageBox.Yes)
    w.batch.click()
    assert w.regions==[manual]
    w.undo_btn.click()
    assert set(w.regions)=={manual,big,other}
    w.preview.click()
    assert w.preview.isChecked() and not w.batch.isEnabled()
    w.close()
