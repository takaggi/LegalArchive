import os
from pathlib import Path
import hashlib
import pytest
import pymupdf as pdf
from pypdf import PdfReader

os.environ["QT_QPA_PLATFORM"] = "windows" if os.name == "nt" else "offscreen"
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from legalarchive.engine import RULES, detect, export, Region
from legalarchive.__main__ import Window, STYLE

NAME = "林示例"
EMAIL = "fiction@example.invalid"
LINES = [NAME + "    " + NAME, "虚构科技有限公司", "示例路十八号",
         "11000019990101001X", "13800000000", "6222000000000000",
         EMAIL, "91310000MA1234567X"]


def generate(path):
    with pdf.open() as doc:
        for n in range(3):
            page = doc.new_page(width=505+n*10, height=640)
            def draw(mode):
                for j, line in enumerate(LINES):
                    page.insert_text((55, 105+45*j), line, fontsize=16,
                                     fontname="china-s" if j < 3 else "helv", render_mode=mode)
            page.insert_text((54, 50), f"DEMO  /  PAGE {n+1}", fontsize=18)
            page.draw_rect((55, 500, 135, 560), fill=(1, 0, 0))
            draw(0)
            if n:
                pix = page.get_pixmap(matrix=pdf.Matrix(2, 2))
                page.set_contents(page.get_contents()[0])
                doc.update_stream(page.get_contents()[0], b"")
                page.insert_image(page.rect, pixmap=pix)
                draw(3)
            if n == 2:
                page.set_rotation(90)
        doc[0].add_text_annot((400, 100), EMAIL)
        doc.set_metadata({"author": EMAIL})
        doc.set_xml_metadata("<secret>"+EMAIL+"</secret>")
        doc.embfile_add("private.txt", EMAIL.encode())
        doc.save(path, deflate=True, garbage=4)


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "虚构样本.pdf"
    generate(path)
    return path


def test_privacy(sample):
    before = hashlib.sha256(sample.read_bytes()).digest()
    target = sample.with_name("copy.pdf")
    with pdf.open(sample) as doc:
        assert doc.embfile_count() == 1
        assert not doc[0].get_images()
        assert doc[1].get_images() and EMAIL in doc[1].get_text()
        marks = []
        for page in doc:
            original_rules = {"身份证号", "手机号", "银行卡号", "电子邮箱", "统一社会信用代码"}
            detected = detect(page, LINES[1:3]+[NAME], original_rules)
            assert len(detected) == 9
            assert {m.label for m in detected} == original_rules | {"关键词"}
            marks.extend(detected)
            marks.append(Region(page.number, tuple(pdf.Rect(50, 490, 145, 570)*page.rotation_matrix)))
        with pytest.raises(FileExistsError):
            export(doc, sample, marks)
        export(doc, target, marks)
        assert before == hashlib.sha256(sample.read_bytes()).digest()
        with pdf.open(target) as out:
            assert len(out) == len(doc)
            assert not out.embfile_count() and not out.get_xml_metadata()
            assert not out.metadata["author"]
            for i, page in enumerate(out):
                assert page.rect == doc[i].rect
                assert not page.get_text() and not list(page.annots())
                assert len(page.get_images()) == 1
                raw = pdf.Pixmap(out, page.get_images()[0][0])
                original = doc[i].get_pixmap(matrix=pdf.Matrix(3,3))
                assert (raw.width, raw.height) == (original.width, original.height)
                for r in marks:
                    if r.page == i:
                        box = (pdf.Rect(r.box)*pdf.Matrix(3,3)).irect
                        assert raw.color_count(clip=box) == 1
                        assert raw.pixel(box.x0+3, box.y0+3) == (0, 0, 0)
                        assert original.color_count(clip=box) > 1
                        original.set_rect(box, (0,0,0))
                assert original.samples == raw.samples
            for x in range(1, out.xref_length()):
                assert EMAIL.encode() not in (out.xref_stream(x) or b"")
    assert EMAIL.encode() not in target.read_bytes()
    reader = PdfReader(target)
    assert not reader.attachments and all(not p.extract_text() for p in reader.pages)


def test_ui(sample, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    def fail(*args):
        pytest.fail(str(args[-1]))
    monkeypatch.setattr(QMessageBox, "warning", fail)
    monkeypatch.setattr(QMessageBox, "information", fail)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sample))])
    args = (Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    enter = QDragEnterEvent(QPointF(10, 10), *args)
    w.dragEnterEvent(enter)
    assert enter.isAccepted()
    w.dropEvent(QDropEvent(QPointF(10,10), *args))
    w.words.setPlainText(NAME)
    w.mode.setCurrentIndex(1)
    w.checks["公司全称"].setChecked(False)
    w.find.click()
    wait_scan(w)
    assert len(w.regions) == 21
    w.next.click()
    assert w.index == 1
    w.prev.click()
    w.scale(1.1)
    assert w.index == 0
    c = w.canvas
    def drag(a, b):
        src, dst = [c.mapFromScene(QPointF(*p)*w.zoom) for p in (a,b)]
        QTest.mousePress(c.viewport(), Qt.LeftButton, pos=src)
        QTest.mouseMove(c.viewport(), dst)
        QTest.mouseRelease(c.viewport(), Qt.LeftButton, pos=dst)
    drag((48, 490), (148, 570))
    assert len(w.regions) == 22
    drag((80,510), (85,515))
    assert abs(w.regions[-1].box[0]-53)<1
    drag((153,575), (163,585))
    assert abs(w.regions[-1].box[2]-163)<1
    w.delete_btn.click()
    assert len(w.regions) == 21
    w.undo_btn.click()
    assert len(w.regions) == 22
    w.preview.click()
    assert c.preview
    assert w.pages.item(0).icon().cacheKey() != w.icons[0].cacheKey()
    w.preview.click()
    w.grab().save(".cache/ui02.png")
    from PySide6.QtWidgets import QFileDialog
    output = sample.with_name("gui.pdf")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(output), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    w.save.click()
    wait_task(w)
    with pdf.open(output) as result:
        assert len(result) == 3 and not result[1].get_text()
        result[0].get_pixmap().save(".cache/result02.png")
    saved = w.regions.copy()
    w.mode.setCurrentIndex(2)
    w.find.click()
    assert w.cancel.isVisible()
    w.cancel.click()
    assert not w.busy and w.worker is not None and w.regions == saved
    w.regions.clear()
    w.close()


def wait_task(w):
    from time import monotonic
    deadline = monotonic() + 90
    while w.busy and monotonic() < deadline:
        QTest.qWait(30)
    assert not w.busy, w.message.text()


def wait_scan(w):
    wait_task(w)
    assert w.worker is not None, w.message.text()


def test_live_ocr_ui(tmp_path, monkeypatch):
    from test_v02 import make_demo
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QTimer
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    app = QApplication.instance() or QApplication([])
    sample = tmp_path / "中文扫描样本.pdf"
    make_demo(sample)
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    w.load(str(sample))
    w.words.setPlainText("有限公司")
    ticks = []
    QTimer.singleShot(50, lambda: ticks.append(w.busy))
    w.find.click()
    wait_scan(w)
    assert ticks == [True]
    assert len(w.stats) == 6 and all(n >= 2 for _, n in w.stats.values())
    w.words.setPlainText("科技")
    w.find.click()
    wait_scan(w)
    assert all("缓存" in w.stats[i][0] for i in range(1, 6))
    w.pages.setCurrentRow(2)
    w.scale(1.6)
    for region, item in w.canvas.items_map.items():
        assert all(abs(a*1.6-b) < .01 for a,b in zip(region.box, item.rect().getCoords()))
    w.preview.click()
    assert w.canvas.preview and w.canvas.zoom == 1.6
    monkeypatch.setattr(w, "confirm", lambda: True)
    w.close_btn.click()
    assert not w.doc and not w.stats and not w.history and not w.regions
    assert w.worker is None and not w.words.toPlainText()
    w.close()


def test_image_only(tmp_path):
    with pdf.open() as doc:
        page = doc.new_page(width=200, height=100)
        page.insert_text((10, 40), EMAIL)
        pix = page.get_pixmap()
        with pdf.open() as scan:
            p = scan.new_page(width=200, height=100)
            p.insert_image(p.rect, pixmap=pix)
            assert not detect(p, [EMAIL], RULES)
            path = tmp_path / "manual.pdf"
            export(scan, path, [Region(0, (0, 0, 200, 60))])
            with pdf.open(path) as result:
                raw = pdf.Pixmap(result, result[0].get_images()[0][0])
                assert raw.color_count() == 2
                assert raw.pixel(30, 120) == (0, 0, 0)
                assert raw.pixel(30, 260) == (255, 255, 255)


def test_rules_and_control():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 50), "ABC abc  AB C")
        page.insert_text((20, 100), "+86 138-0000-0000")
        assert len(detect(page, ["abc"], [])) == 3
        assert not detect(page, [], [])
        assert [r.label for r in detect(page, [], ["手机号"])] == ["手机号"]


if __name__ == "__main__":
    generate(Path(".cache/demo.pdf"))
