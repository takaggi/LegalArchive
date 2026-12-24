"""Qt controller for a single local export. Only the parent can publish the PDF."""
import json
from pathlib import Path
import sys
from time import monotonic

from PySide6.QtCore import QProcess, QTimer, Signal

from .engine import publish, staging_path
from .scanning import duration


class ExportJob(QProcess):
    updated = Signal(int, str)
    completed = Signal(str)

    def __init__(self, window, target):
        super().__init__(window)
        self.target = target.absolute()
        self.staged = staging_path(self.target)
        self.total = len(window.doc)
        self.pages = 0
        self.cancelled = self.owned = self.done = False
        self.result = ""
        # Freeze only the geometry. No document handles or recognised strings cross processes.
        self.payload = json.dumps(dict(
            source=str(Path(window.doc.name).absolute()), stamp=window.stamp,
            pages=self.total, staged=str(self.staged),
            regions=[(r.page, r.box) for r in window.regions],
        ), allow_nan=False).encode("ascii") + b"\n"
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.report)
        self.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        self.setStandardErrorFile(QProcess.nullDevice())
        self.readyReadStandardOutput.connect(self.read_events)
        self.finished.connect(self.finish)
        self.errorOccurred.connect(self.process_error)

    def begin(self):
        self.start_time = monotonic()
        self.timer.start(250)
        self.report()
        self.start(str(Path(sys.executable).with_name("python.exe")),
                   ["-E", "-s", "-m", "legalarchive.export_worker"])
        if not self.done and self.write(self.payload) < 0:
            self.closeWriteChannel()
        self.payload = None

    def cancel(self):
        self.cancelled = True
        self.closeWriteChannel()

    def report(self):
        elapsed = monotonic() - self.start_time
        suffix = ""
        if not self.done and not self.cancelled:
            left = duration(elapsed * (self.total-self.pages) / self.pages) if self.pages else "估算中"
            suffix = "正在写入文件" if self.pages == self.total else f"预计剩余 {left}"
        self.updated.emit(self.pages,
            f"已渲染 {self.pages}/{self.total} 页    {100*self.pages//self.total}%"
            f"     已耗时 {duration(elapsed)}     {suffix}")

    def read_events(self):
        while self.canReadLine():
            line = bytes(self.readLine()).strip()
            if not line.startswith(b"export:"):
                continue
            event = line[7:].decode("ascii", errors="ignore")
            if event == "opened":
                self.owned = True
            elif event.isdecimal():
                self.pages = int(event)
                self.report()
            else:
                self.result = event
                self.closeWriteChannel()

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.finish(-1, QProcess.CrashExit)
        else:
            self.closeWriteChannel()

    def finish(self, code, status):
        if self.done:
            return
        self.timer.stop()
        self.read_events()
        self.done = True
        error = ""
        if not self.cancelled:
            if (status == QProcess.NormalExit and code == 0 and self.owned
                    and self.result == "ready" and self.pages == self.total):
                try:
                    publish(self.staged, self.target)
                    self.owned = False
                except FileExistsError:
                    error = "目标文件已存在，未覆盖。请另选文件名。"
                except OSError:
                    error = "无法保存副本，请检查文件占用和目录权限。"
            else:
                error = {
                    "changed": "原文件发生变化，已停止导出。请重新打开并复核标记。",
                    "io": "无法读写文件，请检查文件占用、权限及磁盘空间。",
                }.get(self.result, "重建失败，请检查原文件、遮挡区域及页面尺寸。")
        if self.owned:
            try:
                self.staged.unlink(missing_ok=True)
            except OSError:
                error = f"临时文件被占用，请解除占用后删除\n{self.staged}"
        self.report()
        self.completed.emit(error)
        self.deleteLater()
