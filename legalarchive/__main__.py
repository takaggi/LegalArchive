from pathlib import Path
import sys
import json
import pymupdf as pdf
from PySide6.QtCore import Qt, QSize, QEventLoop, QProcess
from PySide6.QtGui import QIcon, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton,
    QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QCheckBox, QProgressBar,
    QFileDialog, QMessageBox, QSplitter, QScrollArea, QAbstractItemView, QComboBox,
)
from .engine import RULES, Region, render, export
from .canvas import Canvas, bitmap

STYLE = """
* {font-family:'Microsoft YaHei UI'; font-size:14px; color:#1c324d}
QMainWindow, QWidget#panel {background:white}
QLabel#brand {font-size:19px;font-weight:bold;color:#123654}
QLabel#heading {font-size:15px;font-weight:bold}
QLabel#note {font-size:12px;color:#546982}
QPushButton {background:white;border:1px solid #cfdae5;border-radius:6px;padding:7px 11px}
QPushButton:hover {background:#edf4fa}
QPushButton#primary, QPushButton:checked {background:#006e69;color:white;border-color:#006e69}
QPushButton#primary:hover {background:#005955}
QPushButton:disabled, QPushButton#primary:disabled {background:#eef2f6;color:#8997a6;border-color:#e1e7ed}
QPlainTextEdit {border:1px solid #cedae6;border-radius:6px;padding:6px}
QListWidget,QGraphicsView,QScrollArea {border:none}
QListWidget::item {padding:7px;border-radius:6px;background:#f1f5f8;margin:4px}
QListWidget::item:selected {background:#d1eee9;color:#006e69}
QSplitter::handle {background:#e0e7ef}
QProgressBar {background:#e5ebf1;border:none;border-radius:3px}
QProgressBar::chunk {background:#00887e;border-radius:3px}
QCheckBox {spacing:8px}
"""


def label(title, name="heading"):
    w = QLabel(title)
    w.setObjectName(name)
    w.setTextFormat(Qt.PlainText)
    return w


def button(title, callback, primary=False):
    b = QPushButton(title)
    b.clicked.connect(callback)
    if primary:
        b.setObjectName("primary")
    return b


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LegalArchive V0.2  ·  律师智能卷宗归档助手")
        self.worker = None
        self.stats = {}
        self.setAcceptDrops(True)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1280, screen.width()-30), min(840, screen.height()-48))
        self.doc = None
        self.regions, self.history = [], []
        self.index, self.zoom = 0, 1
        self.busy = False
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 10, 14, 8)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(label("LegalArchive", "brand"))
        bar.addWidget(label("  /  PDF 脱敏   ", "note"))
        self.open_btn = button("打开 PDF", self.choose, True)
        bar.addWidget(self.open_btn)
        self.close_btn = button("关闭文件", self.close_file)
        bar.addWidget(self.close_btn)
        self.filename = label("未导入文件", "note")
        self.filename.setMaximumWidth(130)
        bar.addWidget(self.filename)
        bar.addStretch()
        self.prev = button("上一页", lambda: self.jump(-1))
        self.next = button("下一页", lambda: self.jump(1))
        self.percent = label("100%", "note")
        self.preview = button("脱敏预览", self.toggle_preview)
        self.preview.setCheckable(True)
        self.controls = [self.prev, self.next, button("−", lambda: self.scale(self.zoom/1.2)),
                         self.percent, button("＋", lambda: self.scale(self.zoom*1.2)),
                         button("适宽", self.fit), self.preview]
        for w in self.controls:
            bar.addWidget(w)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        self.pages = QListWidget()
        self.pages.setMinimumWidth(130)
        self.pages.setIconSize(QSize(102, 136))
        self.pages.setViewMode(QListWidget.IconMode)
        self.pages.setMovement(QListWidget.Static)
        self.pages.setResizeMode(QListWidget.Adjust)
        self.pages.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.pages.currentRowChanged.connect(self.goto)
        split.addWidget(self.pages)
        self.canvas = Canvas()
        self.canvas.dropped.connect(self.load)
        self.canvas.edited.connect(self.edit)
        self.canvas.selected.connect(self.selection)
        self.canvas.setMinimumWidth(320)
        split.addWidget(self.canvas)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setMinimumWidth(265)
        panel = QWidget()
        panel.setObjectName("panel")
        area.setWidget(panel)
        right = QVBoxLayout(panel)
        right.setSpacing(10)
        right.addWidget(label("敏感关键词"))
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("每行一个关键词\n例如：张某某\n示例科技有限公司")
        self.words.setFixedHeight(76)
        right.addWidget(self.words)
        right.addWidget(label("自动识别"))
        self.mode = QComboBox()
        for title, key in [("混合智能识别", "auto"), ("PDF 文字层识别", "text"), ("OCR 图像识别", "ocr")]:
            self.mode.addItem(title, key)
        self.mode.setMinimumHeight(32)
        right.addWidget(self.mode)
        self.checks = {}
        for i, name in enumerate(RULES):
            if not i % 2:
                pair = QHBoxLayout()
                right.addLayout(pair)
            cb = QCheckBox(name)
            cb.setChecked(True)
            pair.addWidget(cb)
            self.checks[name] = cb
        self.find = button("识别全部页面", self.scan, True)
        right.addWidget(self.find)
        note = label("本地识别可能漏检或误报。重新识别会替换自动结果，保留手动框。", "note")
        note.setWordWrap(True)
        right.addWidget(note)
        right.addWidget(label("审核与调整"))
        self.info = label("在页面上拖动鼠标即可框选", "note")
        right.addWidget(self.info)
        actions = QHBoxLayout()
        self.undo_btn = button("撤销", self.undo)
        self.delete_btn = button("删除选中", self.remove)
        actions.addWidget(self.undo_btn)
        actions.addWidget(self.delete_btn)
        right.addLayout(actions)
        hint = label("点击选框后拖动可移动，拖动右下角可调整大小。调整后视为手动框。", "note")
        hint.setWordWrap(True)
        right.addWidget(hint)
        right.addStretch()
        warn = label("请逐页复核。导出为图片型 PDF，全部文字将不可检索，原签名失效。", "note")
        warn.setWordWrap(True)
        right.addWidget(warn)
        self.save = button("导出脱敏副本", self.save_as, True)
        right.addWidget(self.save)
        split.addWidget(area)
        split.setSizes([158, 815, 279])
        split.setStretchFactor(1, 1)
        bottom = QHBoxLayout()
        self.cancel = button("取消识别", self.cancel_scan)
        self.cancel.hide()
        self.split = split
        self.bar = bar
        layout.addLayout(bottom)
        self.status = label("", "note")
        self.message = label("仅本地处理", "note")
        self.progress = QProgressBar()
        self.progress.setFixedSize(125, 6)
        self.progress.setTextVisible(False)
        for w in (self.status, self.message, self.progress):
            bottom.addWidget(w)
        bottom.insertStretch(1)
        bottom.addWidget(self.cancel)
        for seq, func in [("Ctrl+O", self.choose), ("Ctrl+Z", self.undo), ("Delete", self.remove)]:
            shortcut = QShortcut(seq, self)
            shortcut.activated.connect(func)
        self.canvas.scene().addText("打开 PDF 或拖放文件到这里").setDefaultTextColor(Qt.darkGray)
        self.update_status()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            self.load(event.mimeData().urls()[0].toLocalFile())

    def choose(self):
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "打开本地 PDF", str(Path.cwd()), "PDF (*.pdf)")
        if path:
            self.load(path)

    def confirm(self):
        return not self.regions or QMessageBox.question(
            self, "放弃当前标记？", "当前标记仅保存在内存中，继续将丢弃标记。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def closeEvent(self, event):
        if self.busy and self.worker is not None:
            self.cancel_scan()
        if self.busy or not self.confirm():
            event.ignore()
        elif self.doc:
            self.release()

    def release(self):
        self.stop_worker()
        self.doc.close()
        self.doc = None
        self.regions, self.history, self.icons, self.stats = [], [], [], {}
        self.pages.clear()
        self.canvas.display_empty()
        self.words.clear()
        self.words.document().clearUndoRedoStacks()
        self.preview.setChecked(False)
        self.filename.setText("未导入文件")
        self.index = 0

    def close_file(self):
        if self.doc and not self.busy and self.confirm():
            self.release()
            self.canvas.scene().addText("打开 PDF 或拖放文件到这里")
            self.progress.setValue(0)
            self.message.setText("文件及识别缓存已关闭")
            self.update_status()

    def tick(self, n):
        self.progress.setValue(n)
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

    def task(self, title, action):
        if self.busy:
            return
        self.busy = True
        self.progress.setRange(0, len(self.doc) if self.doc else 1)
        self.message.setText(title)
        self.tick(0)
        try:
            action()
            self.message.setText("处理完成  ·  仅本地运行")
        except Exception as exc:
            self.message.setText("操作未完成")
            QMessageBox.warning(self, title, str(exc))
        finally:
            self.busy = False
            self.update_status()

    def load(self, path):
        if self.busy or not path or not self.confirm():
            return

        def read():
            stat = Path(path).stat()
            doc = pdf.open(path)
            try:
                if not doc.is_pdf or doc.needs_pass or not len(doc):
                    raise ValueError("请选择非空、无需密码的 PDF。")
                self.progress.setMaximum(len(doc))
                icons = []
                for i, page in enumerate(doc):
                    icons.append(QIcon(bitmap(render(page, min(102/page.rect.width, 136/page.rect.height)))))
                    self.tick(i+1)
            except Exception:
                doc.close()
                raise
            if self.doc:
                self.release()
            self.doc = doc
            self.stamp = [stat.st_size, stat.st_mtime_ns]
            self.icons = icons
            self.regions, self.history = [], []
            self.preview.setChecked(False)
            self.words.clear()
            self.filename.setText(Path(path).name)
            self.pages.clear()
            for i, icon in enumerate(icons):
                self.pages.addItem(QListWidgetItem(icon, f"第 {i+1} 页"))
            self.index = 0
            self.zoom = self.fit_scale()
            self.pages.setCurrentRow(0)

        self.task("正在生成缩略图", read)

    def update_status(self):
        self.close_btn.setEnabled(bool(self.doc))
        for w in self.controls + [self.find]:
            w.setEnabled(bool(self.doc))
        n = len(self.doc) if self.doc else 0
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index+1 < n)
        auto = sum(r.label != "手动" for r in self.regions)
        here = sum(r.page == self.index for r in self.regions)
        self.status.setText(f"第 {self.index+1 if n else 0} / {n} 页     自动识别 {auto} 处     手动 {len(self.regions)-auto} 处     本页 {here} 处")
        self.save.setEnabled(bool(self.regions))
        self.undo_btn.setEnabled(bool(self.history))
        self.delete_btn.setEnabled(self.canvas.active is not None)
        self.percent.setText(f"{self.zoom:.0%}")

    def selection(self, region):
        self.delete_btn.setEnabled(region is not None)
        self.info.setText("已选中 · " + region.label if region else
                          "预览中，关闭预览可编辑" if self.preview.isChecked() else "在页面上拖动鼠标即可框选")

    def jump(self, offset):
        self.pages.setCurrentRow(self.index + offset)

    def goto(self, i):
        if i >= 0 and self.doc:
            self.index = i
            self.refresh()
            self.canvas.verticalScrollBar().setValue(0)

    def fit_scale(self):
        return min(4, max(.05, (self.canvas.viewport().width()-56)/self.doc[self.index].rect.width))

    def fit(self):
        self.scale(self.fit_scale())

    def scale(self, value):
        self.zoom = max(.05, min(4, value))
        self.refresh()

    def thumbnails(self):
        grouped = {}
        if self.preview.isChecked():
            for r in self.regions:
                grouped.setdefault(r.page, []).append(r)
        for i, original in enumerate(self.icons):
            icon = original
            if i in grouped:
                page = self.doc[i]
                scale = min(102/page.rect.width, 136/page.rect.height)
                icon = QIcon(bitmap(render(page, scale, grouped[i])))
            self.pages.item(i).setIcon(icon)

    def toggle_preview(self):
        self.thumbnails()
        self.refresh()

    def refresh(self, checked=False, active=None):
        if self.doc:
            page = self.doc[self.index]
            preview = self.preview.isChecked()
            try:
                pix = render(page, self.zoom, self.regions if preview else ())
                self.canvas.display(pix, page, self.zoom, self.regions, preview, active)
            except Exception as exc:
                self.canvas.display_empty()
                QMessageBox.warning(self, "页面渲染失败", str(exc))
        self.update_status()

    def replace(self, regions, active=None):
        if self.regions != regions:
            self.history = self.history[-49:] + [(self.index, self.regions)]
            self.regions = regions
        self.refresh(active=active)

    def edit(self, old, new):
        self.replace([r for r in self.regions if r not in (old, new)] + [new], new)

    def remove(self):
        if not self.busy and self.canvas.active and not self.words.hasFocus():
            self.replace([r for r in self.regions if r != self.canvas.active])

    def undo(self):
        if self.busy:
            return
        if self.words.hasFocus():
            self.words.undo()
        elif self.history:
            i, self.regions = self.history.pop()
            if self.preview.isChecked():
                self.thumbnails()
            self.pages.setCurrentRow(i)
            self.refresh()

    def scan(self):
        if self.busy or not self.doc:
            return
        self.busy = True
        self.split.setEnabled(False)
        for i in range(self.bar.count()):
            widget = self.bar.itemAt(i).widget()
            if widget:
                widget.setEnabled(False)
        self.cancel.show()
        self.progress.setRange(0, len(self.doc))
        self.progress.setValue(0)
        self.message.setText("正在启动本地识别…")
        self.pending, self.pending_stats = [], {}
        if self.worker is None:
            child = QProcess(self)
            self.worker = child
            child.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
            child.setStandardErrorFile(QProcess.nullDevice())
            child.readyReadStandardOutput.connect(self.events_ready)
            child.errorOccurred.connect(self.worker_error)
            child.finished.connect(self.worker_error)
            child.start(str(Path(sys.executable).with_name("python.exe")),
                        ["-E", "-s", "-m", "legalarchive.worker"])
        request = dict(path=str(Path(self.doc.name).resolve()), stamp=self.stamp,
                       mode=self.mode.currentData(), keywords=self.words.toPlainText().splitlines(),
                       enabled=[k for k, v in self.checks.items() if v.isChecked()])
        if self.worker and self.worker.write(json.dumps(request).encode("ascii")+b"\n") < 0:
            self.cancel_scan("无法发送识别任务")

    def events_ready(self):
        child = self.sender()
        while self.worker is child and child.canReadLine():
            try:
                event, *args = json.loads(bytes(child.readLine()))
            except ValueError:
                self.cancel_scan("本地识别进程异常")
                return
            if event == "progress":
                i, stage = args
                self.message.setText(f"{stage} · 第 {i+1}/{len(self.doc)} 页")
            elif event == "page":
                i, source, boxes = args
                self.pending_stats[i] = (source, len(boxes))
                self.pending.extend(Region(i, tuple(b), name) for b, name in boxes)
                self.progress.setValue(i+1)
            elif event == "done":
                if len(self.pending_stats) != len(self.doc):
                    self.cancel_scan("识别结果不完整")
                    return
                self.stats = self.pending_stats
                for i, (source, count) in self.stats.items():
                    item = self.pages.item(i)
                    item.setText(f"第 {i+1} 页 · {count} 处")
                    item.setToolTip(f"最近识别：{source}，{count} 处候选")
                self.preview.setChecked(False)
                self.thumbnails()
                self.replace([r for r in self.regions if r.label == "手动"] + self.pending)
                count = len(self.pending)
                cached = sum("缓存" in source for source, _ in self.stats.values())
                self.finish_scan(f"完成 · {count} 处 · 缓存复用 {cached} 页")
                if not count:
                    QMessageBox.information(self, "未找到匹配",
                        "未找到自动匹配项。请检查关键词、切换 OCR 图像识别或手动框选。")
            elif event == "error":
                self.cancel_scan(args[0])
                QMessageBox.warning(self, "识别未完成", args[0])

    def stop_worker(self):
        child, self.worker = self.worker, None
        if child:
            child.kill()
            child.waitForFinished(1500)
            child.deleteLater()

    def worker_error(self, *args):
        if self.sender() is self.worker:
            self.cancel_scan("识别进程退出，请重试")

    def cancel_scan(self, reason=False):
        self.stop_worker()
        self.progress.setValue(0)
        self.finish_scan(reason or "已取消 · 保留原标记")

    def finish_scan(self, message):
        self.pending, self.pending_stats = [], {}
        self.busy = False
        self.cancel.hide()
        self.split.setEnabled(True)
        for i in range(self.bar.count()):
            widget = self.bar.itemAt(i).widget()
            if widget:
                widget.setEnabled(True)
        self.message.setText(message)
        self.update_status()

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "另存为新文件", str(Path(self.doc.name).with_name(
            Path(self.doc.name).stem+"_脱敏.pdf")), "PDF (*.pdf)", options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".pdf")
        if target.exists():
            QMessageBox.warning(self, "禁止覆盖", "文件已存在，请选择新文件名。")
            return

        def write():
            export(self.doc, target, self.regions, self.tick)
            QMessageBox.information(self, "导出完成", f"已生成图片型副本，请复核后再分享。\n{target}")

        self.task("正在重建脱敏副本", write)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec())
