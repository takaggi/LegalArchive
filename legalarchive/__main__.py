from pathlib import Path
import sys
import pymupdf as pdf
from PySide6.QtCore import Qt, QSize, QEventLoop
from PySide6.QtGui import QIcon, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton,
    QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QCheckBox, QProgressBar,
    QFileDialog, QMessageBox, QSplitter, QScrollArea, QAbstractItemView, QComboBox, QDialog,
)
from . import __version__
from .engine import RULES, render
from .exporting import ExportJob
from .matching import VISUAL_RULES
from .scanning import Scanning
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


class Window(QMainWindow, Scanning):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"LegalArchive V{__version__}  ·  律师智能卷宗归档助手")
        self.export_job = None
        self.init_scan()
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
        right.setSpacing(6)
        right.addWidget(label("敏感关键词"))
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("每行一个关键词\n例如：张某某")
        self.words.setFixedHeight(66)
        right.addWidget(self.words)
        right.addWidget(label("自动识别"))
        self.mode = QComboBox()
        for title, key in [("混合智能识别", "auto"), ("PDF 文字层识别", "text"), ("OCR 图像识别", "ocr")]:
            self.mode.addItem(title, key)
        self.mode.setMinimumHeight(32)
        right.addWidget(self.mode)
        self.checks = {}
        for i, name in enumerate([*RULES, *VISUAL_RULES]):
            if not i % 2:
                pair = QHBoxLayout()
                right.addLayout(pair)
            cb = QCheckBox(name)
            cb.setChecked(True)
            pair.addWidget(cb)
            self.checks[name] = cb
        self.name_mode = QComboBox()
        self.name_mode.addItem("人名 · 高精度（默认）","precise")
        self.name_mode.addItem("人名 · 高召回","recall")
        self.name_mode.setMinimumHeight(29)
        right.addWidget(self.name_mode)
        self.name_hint = label("", "note")
        self.name_hint.setWordWrap(True)
        self.name_mode.currentIndexChanged.connect(self.update_name_hint)
        self.update_name_hint()
        right.addWidget(self.name_hint)
        self.find = button("识别全部页面", self.scan, True)
        right.addWidget(self.find)
        self.review_names = button("确认人名并全文复查", self.confirm_names)
        right.addWidget(self.review_names)
        right.addWidget(label("审核与调整"))
        self.filter = QComboBox()
        self.filter.addItems(["全部区域", "大框待复核", "关键词", "人名复查", *RULES, *VISUAL_RULES, "手动"])
        self.filter.currentIndexChanged.connect(self.filter_changed)
        self.filter.setMinimumHeight(29)
        right.addWidget(self.filter)
        self.filter_note = label("", "note")
        right.addWidget(self.filter_note)
        review = QHBoxLayout()
        self.next_match = button("下一匹配页", self.jump_match)
        self.batch = button("批量删除", self.batch_delete)
        review.addWidget(self.next_match)
        review.addWidget(self.batch)
        right.addLayout(review)
        self.info = label("在页面上拖动鼠标即可框选", "note")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("background:#edf6f5; color:#124e50; padding:5px 9px")
        layout.addWidget(self.info)
        actions = QHBoxLayout()
        self.undo_btn = button("撤销", self.undo)
        self.delete_btn = button("删除选中", self.remove)
        actions.addWidget(self.undo_btn)
        actions.addWidget(self.delete_btn)
        right.addLayout(actions)
        hint = label("拖框移动，拖右下角缩放。调整后转为手动框。", "note")
        hint.setWordWrap(True)
        right.addWidget(hint)
        right.addStretch()
        warn = label("导出含全部标记，文字不可检索，原签名失效。", "note")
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
        self.pause = button("暂停", self.toggle_pause)
        self.pause.hide()
        self.timing = label("", "note")
        self.timing.hide()
        layout.addWidget(self.timing)
        layout.addLayout(bottom)
        self.status = label("", "note")
        self.message = label("仅本地处理", "note")
        self.progress = QProgressBar()
        self.progress.setFixedSize(125, 6)
        self.progress.setTextVisible(False)
        for w in (self.status, self.message, self.progress):
            bottom.addWidget(w)
        bottom.insertStretch(1)
        bottom.addWidget(self.pause)
        bottom.addWidget(self.cancel)
        self.cancel_export_btn = button("取消导出", self.cancel_export)
        self.cancel_export_btn.hide()
        bottom.addWidget(self.cancel_export_btn)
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
        if self.export_job:
            self.cancel_export()
            event.ignore()
            return
        if self.scanning:
            self.cancel_scan()
        if self.busy or not self.confirm():
            event.ignore()
        elif self.doc:
            self.release()

    def release(self):
        self.stop_worker()
        self.suggestions.clear()
        self.timing.hide()
        self.doc.close()
        self.doc = None
        self.regions, self.history, self.icons, self.stats = [], [], [], {}
        self.dimensions = []
        self.filter.setCurrentIndex(0)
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
                dimensions = []
                for i, page in enumerate(doc):
                    dimensions.append(page.rect)
                    icons.append(QIcon(bitmap(render(page, min(102/page.rect.width, 136/page.rect.height)))))
                    if i % 8 == 7:
                        pdf.TOOLS.store_shrink(75)
                    self.tick(i+1)
            except Exception:
                doc.close()
                raise
            if self.doc:
                self.release()
            self.doc = doc
            self.stamp = [stat.st_size, stat.st_mtime_ns]
            self.icons = icons
            self.dimensions = dimensions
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
        self.close_btn.setEnabled(bool(self.doc) and not self.busy)
        self.find.setEnabled(bool(self.doc) and not self.busy)
        self.review_names.setEnabled(bool(self.suggestions) and not self.busy and bool(self.doc))
        self.review_names.setText(f"确认人名并全文复查（{len(self.suggestions)}）")
        self.open_btn.setEnabled(not self.busy)
        for w in [self.mode, self.name_mode, self.words, *self.checks.values()]:
            w.setEnabled(not self.scanning)
        for w in self.controls:
            w.setEnabled(bool(self.doc))
        n = len(self.doc) if self.doc else 0
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index+1 < n)
        auto = sum(r.label != "手动" for r in self.regions)
        here = sum(r.page == self.index for r in self.regions)
        self.status.setText(f"第 {self.index+1 if n else 0} / {n} 页     自动识别 {auto} 处     手动 {len(self.regions)-auto} 处     本页 {here} 处")
        self.save.setEnabled(bool(self.regions) and not self.busy)
        self.undo_btn.setEnabled(bool(self.history))
        self.delete_btn.setEnabled(self.canvas.active is not None)
        self.percent.setText(f"{self.zoom:.0%}")
        count = sum(self.matches(r) for r in self.regions)
        large = sum(r.large(self.dimensions[r.page]) for r in self.regions)
        self.filter_note.setText(f"全卷匹配 {count} 处  ·  大框待复核 {large} 处")
        self.filter_note.setStyleSheet("color:#b00046;font-weight:bold" if large else "")
        self.next_match.setEnabled(count>0)
        self.batch.setEnabled(bool(count and self.filter.currentIndex() and
                                   self.filter.currentText()!="手动" and not self.scanning
                                   and not self.preview.isChecked()))
        self.filter.setEnabled(not self.preview.isChecked())

    def update_name_hint(self):
        self.name_hint.setText("优先减少误报，独立短姓名可能遗漏，请逐页复核。" if
                              self.name_mode.currentData()=="precise" else
                              "扩大人名候选范围，短词可能误报，请逐项复核。")

    def confirm_names(self):
        if not self.suggestions or self.busy:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("确认人名候选")
        dialog.resize(420,460)
        layout = QVBoxLayout(dialog)
        hint = label("仅勾选确定的人名。按当前识别模式全文查找同名文字，保留已有框。"
                     "同名不一定是同一人，新增区域可按「人名复查」筛选。","note")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        names = QListWidget()
        layout.addWidget(names)
        for name in sorted(self.suggestions):
            item = QListWidgetItem(name,names)
            item.setCheckState(Qt.Unchecked)
        ok = button("按勾选姓名全文补标",dialog.accept,True)
        ok.setEnabled(False)
        names.itemChanged.connect(lambda:ok.setEnabled(any(
            names.item(i).checkState()==Qt.Checked for i in range(names.count()))))
        layout.addWidget(ok)
        layout.addWidget(button("取消",dialog.reject))
        accepted = dialog.exec()==QDialog.Accepted
        chosen = [names.item(i).text() for i in range(names.count())
                  if names.item(i).checkState()==Qt.Checked] if accepted else []
        names.clear()
        dialog.deleteLater()
        if chosen:
            if self.preview.isChecked():
                self.preview.setChecked(False)
                self.thumbnails()
                self.refresh()
            self.filter.setCurrentIndex(0)
            self.scan(confirmed=chosen)

    def matches(self, r):
        kind = self.filter.currentText()
        if kind=="大框待复核":
            return r.large(self.dimensions[r.page])
        return kind=="全部区域" or r.label==kind

    def mark_page(self, i):
        marks = [r for r in self.regions if r.page==i]
        flag = "⚠ " if any(r.large(self.dimensions[i]) for r in marks) else ""
        self.pages.item(i).setText(f"{flag}第 {i+1} 页 · {len(marks)} 处")

    def filter_changed(self):
        if self.doc:
            self.refresh()

    def jump_match(self):
        pages = sorted({r.page for r in self.regions if self.matches(r)})
        if pages:
            self.pages.setCurrentRow(next((p for p in pages if p>self.index),pages[0]))

    def batch_delete(self):
        if not self.batch.isEnabled():
            return
        targets = {r for r in self.regions if r.label!="手动" and self.matches(r)}
        pages = len({r.page for r in targets})
        if targets and QMessageBox.question(self,"确认批量删除",
                f"删除全卷 {pages} 页共 {len(targets)} 处「{self.filter.currentText()}」？"
                "手动框保留。可一次撤销。", QMessageBox.Yes|QMessageBox.No, QMessageBox.No)==QMessageBox.Yes:
            self.replace([r for r in self.regions if r not in targets])

    def selection(self, region):
        self.delete_btn.setEnabled(region is not None)
        self.info.setText(("大框待复核 · " if region.large(self.dimensions[region.page]) else "") +
                          region.describe().replace("\n","     |     ") if region else
                          "预览和导出包含全部标记" if self.preview.isChecked() else "点击区域查看类别、来源和置信度")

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

    def thumbnail(self, i):
        from PySide6.QtGui import QPainter
        from PySide6.QtCore import QRectF
        icon = self.icons[i]
        marks = [r for r in self.regions if r.page == i]
        if self.preview.isChecked() and marks:
            pix = icon.pixmap(self.pages.iconSize()).copy()
            rect = self.doc[i].rect
            painter = QPainter(pix)
            painter.scale(pix.width()/rect.width, pix.height()/rect.height)
            for r in marks:
                x,y,a,b = r.box
                painter.fillRect(QRectF(x,y,a-x,b-y), Qt.black)
            painter.end()
            icon = QIcon(pix)
        self.pages.item(i).setIcon(icon)

    def thumbnails(self):
        for i in range(len(self.icons)):
            self.thumbnail(i)

    def toggle_preview(self):
        self.thumbnails()
        self.refresh()

    def refresh(self, checked=False, active=None):
        if self.doc:
            page = self.doc[self.index]
            preview = self.preview.isChecked()
            try:
                pix = render(page, self.zoom, self.regions if preview else ())
                visible = [r for r in self.regions if r.page == self.index and self.matches(r)]
                self.canvas.display(pix, page, self.zoom, visible, preview, active)
            except Exception as exc:
                self.canvas.display_empty()
                QMessageBox.warning(self, "页面渲染失败", str(exc))
        self.update_status()

    def replace(self, regions, active=None):
        if self.regions != regions:
            old, new = set(self.regions), set(regions)
            removed = [r for r in self.regions if r not in new]
            if self.scanning:
                self.suppressed.update(r for r in removed if r.label != "手动")
            self.history = self.history[-49:] + [(self.index, removed, new-old)]
            self.regions = regions
            for i in {r.page for r in old^new}:
                self.mark_page(i)
        self.refresh(active=active)

    def edit(self, old, new):
        if self.filter.currentText() not in ("全部区域","手动"):
            self.filter.setCurrentIndex(0)
        self.replace([r for r in self.regions if r not in (old, new)] + [new], new)

    def remove(self):
        if self.canvas.active and not self.words.hasFocus():
            self.replace([r for r in self.regions if r != self.canvas.active])

    def undo(self):
        if self.words.hasFocus():
            self.words.undo()
        elif self.history:
            i, removed, added = self.history.pop()
            self.regions = [r for r in self.regions if r not in added and r not in removed] + removed
            for n in {r.page for r in [*removed,*added]}:
                self.mark_page(n)
            if self.scanning:
                self.suppressed.difference_update(removed)
            if self.preview.isChecked():
                self.thumbnails()
            self.pages.setCurrentRow(i)
            self.refresh()

    def save_as(self):
        if self.busy or not self.doc or not self.regions:
            return
        large = sum(r.large(self.dimensions[r.page]) for r in self.regions)
        if large and QMessageBox.question(self,"请核对大框",
                f"有 {large} 处大框。导出包含所有类别（含筛选隐藏区域），确认已复核并继续？",
                QMessageBox.Yes|QMessageBox.No, QMessageBox.No)!=QMessageBox.Yes:
            return
        path, _ = QFileDialog.getSaveFileName(self, "另存为新文件", str(Path(self.doc.name).with_name(
            Path(self.doc.name).stem+"_脱敏.pdf")), "PDF (*.pdf)", options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".pdf")
        try:
            job = ExportJob(self, target)
        except (ValueError, FileExistsError) as exc:
            QMessageBox.warning(self, "无法导出", str(exc))
            return
        except OSError:
            QMessageBox.warning(self, "无法导出", "请检查目标文件名和目录权限。")
            return
        self.busy = True
        self.export_job = job
        self.update_status()
        self.progress.setRange(0, job.total)
        self.timing.show()
        self.message.setText("导出中 · 新修改仅用于下次导出")
        self.cancel_export_btn.setEnabled(True)
        self.cancel_export_btn.show()
        job.updated.connect(self.export_progress)
        job.completed.connect(self.export_finished)
        job.begin()

    def export_progress(self, pages, text):
        self.timing.setText(text)
        self.progress.setValue(pages)

    def cancel_export(self):
        if self.export_job:
            self.cancel_export_btn.setEnabled(False)
            self.message.setText("正在取消导出并清理临时文件…")
            self.export_job.cancel()

    def export_finished(self, error):
        job, self.export_job = self.export_job, None
        self.busy = False
        self.cancel_export_btn.hide()
        self.update_status()
        if error:
            self.message.setText("导出未完成")
            QMessageBox.warning(self, "导出未完成", error)
        elif job.cancelled:
            self.message.setText("导出已取消 · 当前标记已保留")
        else:
            self.message.setText("已按导出开始时的标记生成副本")
            QMessageBox.information(self, "导出完成",
                f"已生成图片型副本。导出期间的修改未包含在内，请复核后再分享。\n{job.target}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec())
