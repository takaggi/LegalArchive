"""One page in flight at a time, with all widget changes on the Qt event loop."""
import json
from pathlib import Path
import sys
from time import monotonic

import pymupdf as pdf
from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer

from .matching import Region


def duration(seconds):
    m, s = divmod(max(0, round(seconds)), 60)
    return f"{m:02d}:{s:02d}"


class Scanning:
    def init_scan(self):
        self.scanning = False
        self.job = 0
        self.suggestions = set()
        self.followup = False
        self.force_cpu = False
        self.clock = QTimer(self)
        self.clock.setInterval(250)
        self.clock.timeout.connect(self.update_time)

    def scan(self, checked=False, *, confirmed=()):
        if self.busy or not self.doc:
            return
        self.busy = self.scanning = True
        self.followup = bool(confirmed)
        self.extra_marks = set()
        if not self.followup:
            self.suggestions.clear()
        self.job += 1
        self.ready = None
        self.paused = self.inflight = False
        self.suppressed = set()
        self.total_hits = self.completed = self.cached = 0
        self.started = monotonic()
        self.pause_start = None
        self.pause_time = 0
        self.clock.start()
        self.timing.show()
        self.update_time()
        self.pause.setText("暂停")
        self.pause.show()
        self.cancel.show()
        self.progress.setRange(0, len(self.doc))
        self.progress.setValue(0)
        self.update_status()
        self.message.setText("正在启动本地识别…")
        self.request = dict(path=str(Path(self.doc.name).resolve()), stamp=self.stamp,
                            name_mode=self.name_mode.currentData(),
                            mode=self.mode.currentData(),keywords=list(confirmed) if self.followup
                            else self.words.toPlainText().splitlines(),
                            enabled=[] if self.followup else [k for k,v in self.checks.items() if v.isChecked()],
                            job=self.job)
        self.next_page()

    def start_worker(self):
        child = QProcess(self)
        self.worker = child
        if self.force_cpu:
            env = QProcessEnvironment.systemEnvironment()
            env.insert("LEGALARCHIVE_DEVICE", "cpu")
            child.setProcessEnvironment(env)
        child.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        child.setStandardErrorFile(QProcess.nullDevice())
        child.readyReadStandardOutput.connect(self.events_ready)
        child.errorOccurred.connect(self.worker_error)
        child.finished.connect(self.worker_error)
        child.start(str(Path(sys.executable).with_name("python.exe")),
                    ["-E", "-s", "-m", "legalarchive.worker"])

    def next_page(self):
        if not self.scanning or self.paused or self.inflight:
            return
        self.inflight = True
        if self.worker is None:
            self.start_worker()
        self.request["index"] = self.completed
        if self.worker is None or self.worker.write(json.dumps(self.request).encode("ascii")+b"\n") < 0:
            self.cancel_scan("无法发送识别任务")

    def update_time(self):
        now = self.pause_start or monotonic()
        elapsed = now - self.started - self.pause_time
        mean = elapsed / self.completed if self.completed else 0
        left = duration(mean*(len(self.doc)-self.completed)) if self.completed else "估算中"
        avg = f"{mean:.2f} 秒/页" if self.completed else "—"
        self.timing.setText(f"已识别 {self.completed}/{len(self.doc)} 页     已耗时 {duration(elapsed)}"
                            f"     平均 {avg}     预计剩余 {left}")

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause.setText("继续" if self.paused else "暂停")
        if self.paused:
            if self.inflight:
                self.message.setText("当前页完成后暂停")
            else:
                self.pause_start = monotonic()
                self.message.setText("已暂停")
        else:
            if self.pause_start:
                self.pause_time += monotonic() - self.pause_start
                self.pause_start = None
            self.message.setText("正在识别")
            self.next_page()

    def events_ready(self):
        child = self.sender()
        while self.worker is child and child.canReadLine():
            try:
                job, event, *args = json.loads(bytes(child.readLine()))
            except ValueError:
                self.cancel_scan("本地识别进程异常")
                return
            if not self.scanning or job != self.job:
                continue
            if event == "progress" and not self.paused:
                i, stage = args
                self.message.setText(f"{stage} · 第 {i+1} 页")
            elif event == "page":
                self.ready = args
                self.apply_page()
            elif event == "error":
                if not self.force_cpu and args[0].startswith("识别失败"):
                    self.stop_worker()
                    self.force_cpu = True
                    self.inflight = False
                    self.message.setText("正在使用独立 CPU 环境重试")
                    QTimer.singleShot(0,self.next_page)
                else:
                    self.cancel_scan(args[0])

    def apply_page(self):
        if not self.scanning or self.ready is None:
            return
        i, source, boxes, suggestions = self.ready
        if self.canvas.start is not None and i == self.index:
            # Never tear down the scene between mouse press and release.
            QTimer.singleShot(35, self.apply_page)
            return
        self.ready = None
        self.inflight = False
        self.suggestions.update(suggestions)
        new = [Region(i,tuple(b),name,method,score,entity_score,model)
               for b,name,method,score,entity_score,model in boxes]
        protected = [pdf.Rect(r.box) for r in self.suppressed if r.page == i]
        if protected:
            new = [r for r in new if not any(
                (pdf.Rect(r.box) & b).get_area() >= .8 * pdf.Rect(r.box).get_area()
                for b in protected)]
        # Put manual marks last for hit testing. Never replace marks on another page.
        if self.followup:
            keep = self.regions
            existing = [pdf.Rect(r.box) for r in keep if r.page==i]
            new = [Region(i,r.box,"人名复查",r.source+" · 已确认关键词",r.confidence)
                   for r in new if not any((a & pdf.Rect(r.box)).get_area()>=.93*pdf.Rect(r.box).get_area()
                                           for a in existing)]
            self.extra_marks.update(new)
        else:
            keep = [r for r in self.regions if r.page != i or r.label == "手动"]
        self.regions = new + keep
        count = sum(r.page==i and r.label!="手动" for r in self.regions)
        self.stats[i] = (source,count)
        item = self.pages.item(i)
        self.mark_page(i)
        item.setToolTip(f"最近识别：{source}，{count} 处候选")
        self.completed += 1
        self.total_hits += len(new)
        self.cached += int("缓存" in source)
        self.progress.setValue(self.completed)
        self.update_time()
        if self.preview.isChecked():
            self.thumbnail(i)
        if i == self.index:
            self.refresh(active=self.canvas.active)
        else:
            self.update_status()
        if self.completed == len(self.doc):
            action = "全文补标" if self.followup else "完成"
            self.finish_scan(f"{action} · {self.total_hits} 处 · 缓存复用 {self.cached} 页")
        elif self.paused:
            self.pause_start = monotonic()
            self.message.setText("已暂停")
        else:
            QTimer.singleShot(0, self.next_page)

    def stop_worker(self):
        child, self.worker = self.worker, None
        if child:
            child.kill()
            child.waitForFinished(1500)
            child.deleteLater()

    def worker_error(self, *args):
        if self.sender() is self.worker:
            self.stop_worker()
            if self.scanning:
                if not self.force_cpu:
                    self.force_cpu = True
                    self.inflight = False
                    self.message.setText("识别进程退出，使用 CPU 重试")
                    QTimer.singleShot(0,self.next_page)
                else:
                    self.cancel_scan("识别进程退出，请重试")

    def cancel_scan(self, reason=False):
        if not self.scanning:
            return
        # No more pages are scheduled. Ignore any late reply, keeping the OCR cache.
        self.finish_scan(reason or f"已取消 · 保留已完成的 {self.completed} 页")

    def finish_scan(self, message):
        if self.followup and self.extra_marks:
            self.history = self.history[-49:] + [(self.index, [],self.extra_marks)]
        self.extra_marks = set()
        self.followup = False
        self.clock.stop()
        self.update_time()
        self.busy = self.scanning = False
        self.request = self.ready = None
        self.suppressed.clear()
        self.pause.hide()
        self.cancel.hide()
        self.message.setText(message)
        self.update_status()
