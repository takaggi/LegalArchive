"""Exercise the real Qt process, using only generated local documents."""
from hashlib import sha256
from time import monotonic

import psutil
import pymupdf as pdf
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from legalarchive.__main__ import Window
from legalarchive.matching import Region
from test_v021 import generate


@pytest.fixture
def session(tmp_path, monkeypatch):
    source = tmp_path / "虚构混合卷.pdf"
    target = tmp_path / "副本.pdf"
    generate(source, 64)
    before = sha256(source.read_bytes()).digest()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    app = QApplication.instance() or QApplication([])
    w = Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    w.load(str(source))
    w.replace([Region(i, (10, 10, 30, 30)) for i in range(64)])
    yield w, source, target, warnings
    if w.export_job:
        w.cancel_export()
        wait_for(lambda: not w.busy)
    w.regions.clear()
    w.close()
    assert sha256(source.read_bytes()).digest() == before
    assert not list(tmp_path.glob("*.part"))


def wait_for(predicate):
    deadline = monotonic() + 60
    while not predicate() and monotonic() < deadline:
        QTest.qWait(10)
    assert predicate()


def test_snapshot_responsiveness_and_cost(session):
    w, source, target, warnings = session
    ticks, rss, progress = [], [], []
    timer = QTimer(w)

    def sample():
        ticks.append(monotonic())
        job = w.export_job
        if job and job.processId():
            try:
                child = psutil.Process(job.processId())
                rss.append(sum(p.memory_info().rss for p in [child, *child.children(recursive=True)]))
            except psutil.NoSuchProcess:
                pass

    timer.timeout.connect(sample)
    timer.start(50)
    started = monotonic()
    w.progress.valueChanged.connect(progress.append)
    w.save.click()
    job = w.export_job
    w.save_as()
    assert job and w.export_job is job and w.busy and not w.save.isEnabled()
    wait_for(lambda: w.progress.value() >= 2 or not w.busy)
    assert w.busy and not target.exists() and w.cancel_export_btn.isVisible()
    assert "预计剩余" in w.timing.text() and "%" in w.timing.text()
    assert not w.find.isEnabled() and not w.close_btn.isEnabled()
    w.next.click()
    assert w.index == 1
    w.pages.setCurrentRow(63)
    zoom = w.zoom
    w.controls[2].click()
    assert w.index == 63 and w.zoom < zoom
    w.preview.click()
    assert w.canvas.preview
    w.preview.click()
    w.edit(w.regions[-1], Region(63, (300, 305, 315, 320)))
    assert w.busy and not w.save.isEnabled()
    wait_for(lambda: not w.busy)
    elapsed = monotonic() - started
    timer.stop()
    assert w.save.isEnabled() and not warnings and "100%" in w.timing.text()
    assert progress[-64:] == list(range(1, 65))
    assert len(ticks) >= 3 and rss
    print(f"64 pages: {elapsed:.2f}s, worker RSS peak {max(rss)/2**20:.1f} MiB, "
          f"source {source.stat().st_size} B, output {target.stat().st_size} B, "
          f"UI ticks {len(ticks)}, longest interval {max(b-a for a,b in zip(ticks,ticks[1:])):.3f}s")
    assert w.regions[-1].box[0] == 300
    with pdf.open(target) as out:
        assert len(out) == 64
        for page in out:
            assert page.rect == w.dimensions[page.number] and not page.get_text()
            pix = pdf.Pixmap(out, page.get_images()[0][0])
            assert pix.pixel(60, 60) == (0, 0, 0)
        assert pix.pixel(910, 930) == (255, 255, 255)


def test_cancel_and_conflict(session):
    w, source, target, warnings = session
    w.save.click()
    wait_for(lambda: w.progress.value() >= 2 or not w.busy)
    assert w.busy and list(target.parent.glob("*.part"))
    w.cancel_export_btn.click()
    wait_for(lambda: not w.busy)
    assert not target.exists() and not list(target.parent.glob("*.part"))
    assert not warnings and "已取消" in w.message.text() and w.save.isEnabled()
    w.save.click()
    with target.open("xb") as existing:
        existing.write(b"other")
        wait_for(lambda: not w.busy)
    assert target.read_bytes() == b"other" and len(warnings) == 1
    w.save.click()
    assert not w.busy and len(warnings) == 2


def test_changed_source_and_close(session):
    w, source, target, warnings = session
    w.save.click()
    w.close()
    wait_for(lambda: not w.busy)
    assert w.isVisible() and not target.exists() and not warnings
    w.stamp[1] -= 1
    w.save.click()
    wait_for(lambda: not w.busy)
    assert len(warnings) == 1 and "原文件发生变化" in warnings[0]
    assert not target.exists() and w.save.isEnabled()


def test_render_failure_and_last_page_cancel(session):
    w, source, target, warnings = session
    w.replace([Region(1, (0, 0, 0, 0))])
    w.save.click()
    wait_for(lambda: not w.busy)
    assert len(warnings) == 1 and not target.exists()
    assert not list(target.parent.glob("*.part"))

    w.replace([Region(0, (10, 10, 30, 30))])
    # The final page signal is emitted before publication, even on a fast disk.
    w.progress.valueChanged.connect(
        lambda page: w.cancel_export_btn.click() if page == 64 else None)
    w.save.click()
    wait_for(lambda: not w.busy)
    assert "已取消" in w.message.text() and len(warnings) == 1
    assert not target.exists() and w.save.isEnabled()
