from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QColor, QImage, QPixmap, QPen, QBrush
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene
from .engine import Region


def bitmap(pix):
    return QPixmap.fromImage(QImage(pix.samples, pix.width, pix.height, pix.stride,
                                    QImage.Format.Format_RGB888).copy())


class Canvas(QGraphicsView):
    edited = Signal(object, object)
    selected = Signal(object)
    dropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignCenter)
        self.setBackgroundBrush(QColor("#e5ebf1"))
        self.setCursor(Qt.CrossCursor)
        self.items_map = {}
        self.active = self.start = self.temp = None
        self.preview = False
        self.bounds = QRectF()
        self.setMouseTracking(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.dropped.emit(e.mimeData().urls()[0].toLocalFile())
            e.acceptProposedAction()

    def display_empty(self):
        self.start = self.temp = None
        self.scene().clear()
        self.items_map.clear()
        self.bounds = QRectF()
        self.select(None)

    def display(self, pix, page, zoom, regions, preview, active=None):
        self.start = self.temp = None
        self.scene().clear()
        self.items_map.clear()
        self.scene().addPixmap(bitmap(pix))
        self.bounds = QRectF(0, 0, page.rect.width * zoom, page.rect.height * zoom)
        self.setSceneRect(self.bounds.adjusted(-18, -18, 18, 18))
        self.page, self.zoom, self.preview = page.number, zoom, preview
        self.page_rect = page.rect
        self.setCursor(Qt.OpenHandCursor if preview else Qt.CrossCursor)
        self.setDragMode(QGraphicsView.ScrollHandDrag if preview else QGraphicsView.NoDrag)
        if not preview:
            for r in regions:
                if r.page == page.number:
                    x, y, a, b = r.box
                    rect = QRectF(x*zoom, y*zoom, (a-x)*zoom, (b-y)*zoom)
                    item = self.scene().addRect(rect)
                    item.setToolTip(r.describe() + " · 拖动移动，拖右下角调整大小")
                    self.items_map[r] = item
        self.select(active)

    def select(self, active):
        self.active = active if active in self.items_map else None
        for r, item in self.items_map.items():
            large = r.large(self.page_rect)
            color = QColor("#1659d3" if r == self.active else "#bd005b" if large else "#e15a31")
            item.setPen(QPen(color, 3 if large else 2 if r == self.active else 1,
                             Qt.DashLine if large else Qt.SolidLine))
            color.setAlpha(70)
            item.setBrush(QBrush(color))
        self.selected.emit(self.active)
        self.viewport().update()

    def drawForeground(self, painter, rect):
        for r, item in self.items_map.items():
            if r.large(self.page_rect):
                badge = QRectF(item.rect().topLeft(), QRectF(0,0,94,22).size())
                painter.fillRect(badge,QColor("#bd005b"))
                painter.setPen(Qt.white)
                painter.drawText(badge,Qt.AlignCenter,"大框待复核")
        if self.active in self.items_map:
            end = self.items_map[self.active].rect().bottomRight()
            painter.fillRect(QRectF(end.x()-4, end.y()-4, 8, 8), QColor("#1659d3"))

    def mousePressEvent(self, e):
        if self.preview or e.button() != Qt.LeftButton or self.bounds.isEmpty():
            return super().mousePressEvent(e)
        p = self.mapToScene(e.position().toPoint())
        if not self.bounds.contains(p):
            return
        self.start = p
        self.mode = "new"
        for r, item in reversed(list(self.items_map.items())):
            if (p-item.rect().bottomRight()).manhattanLength() < 10 or item.rect().contains(p):
                self.select(r)
                self.original = item.rect()
                self.temp = item
                self.mode = "resize" if (p-self.original.bottomRight()).manhattanLength() < 10 else "move"
                return
        self.select(None)
        self.temp = self.scene().addRect(QRectF(p, p), QPen(QColor("#1659d3"), 2),
                                         QBrush(QColor(20, 80, 220, 60)))

    def mouseMoveEvent(self, e):
        if self.start is None:
            return super().mouseMoveEvent(e)
        p = self.mapToScene(e.position().toPoint())
        if self.mode == "move":
            rect = self.original.translated(p-self.start)
            rect.moveLeft(max(0, min(rect.x(), self.bounds.width()-rect.width())))
            rect.moveTop(max(0, min(rect.y(), self.bounds.height()-rect.height())))
        else:
            anchor = self.start if self.mode == "new" else self.original.topLeft()
            rect = QRectF(anchor, p).normalized().intersected(self.bounds)
        self.temp.setRect(rect)

    def mouseReleaseEvent(self, e):
        if self.start is None or e.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(e)
        rect = self.temp.rect()
        self.start = None
        old = self.active
        if min(rect.width(), rect.height()) < 2 or (old and rect == self.original):
            if old:
                self.temp.setRect(self.original)
            else:
                self.scene().removeItem(self.temp)
            return
        box = tuple(v/self.zoom for v in rect.getCoords())
        self.edited.emit(old, Region(self.page, box))
