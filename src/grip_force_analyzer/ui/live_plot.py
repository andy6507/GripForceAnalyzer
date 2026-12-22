"""Rolling graph using camera receipt times."""

from collections import deque
from math import ceil

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtWidgets import QWidget


def plot_samples(points, bridge, interval):
    """Yield measured points and the line style to the previous point."""
    previous = None
    missing = False
    for t, value in points:
        if value is None:
            missing = True
            continue
        style = None
        if previous is not None:
            dt = t - previous
            if not missing and 0 < dt <= max(.09, 1.6 * interval):
                style = "solid"
            elif bridge and 0 < dt <= .25:
                style = "dashed"
        yield t, value, style
        previous, missing = t, False


def draw_trace(painter, points, bridge, interval, position, radius=2):
    prev = None
    measured = QPen(QColor("#159dab"), 2)
    estimate = QPen(QColor("#e49927"), 1.5, Qt.PenStyle.DashLine)
    for t, value, style in plot_samples(points, bridge, interval):
        pos = position(t, value)
        if prev is not None and style:
            painter.setPen(estimate if style == "dashed" else measured)
            painter.drawLine(prev, pos)
        painter.setPen(measured)
        painter.drawEllipse(pos, radius, radius)
        prev = pos


class LivePlot(QWidget):
    details_requested = Signal()

    def __init__(self):
        super().__init__()
        self.points = deque()
        self.bridge = False
        self.interval = .033
        self.setMinimumHeight(94)
        self.setToolTip("두 번 눌러 최근 60초를 자세히 봅니다")

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.details_requested.emit()

    def set_bridge(self, enabled):
        self.bridge = enabled
        self.update()

    def add(self, received, value):
        self.points.append((received, value))
        while self.points[0][0] < received - 60:
            self.points.popleft()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width()-70, self.height()-36
        visible = []
        for sample in reversed(self.points):
            if sample[0] < self.points[-1][0] - 10:
                break
            visible.append(sample)
        peak = max((v for _, v in visible if v is not None), default=0)
        limit = max(10, ceil(peak/10)*10)
        color = self.palette().text().color()
        for i in range(3):
            y = 12 + i*height//2
            painter.setPen(color)
            painter.drawText(2, y+4, f"{limit*(2-i)//2}")
            painter.setPen(QColor(128, 140, 150, 90))
            painter.drawLine(40, y, 40+width, y)
        painter.setPen(color)
        for i in range(6):
            painter.drawText(30+i*width//5, height+30, f"{2*i-10}초")
        def position(t, value):
            return QPointF(40+width*(1+(t-self.points[-1][0])/10), 12+height*(1-value/limit))
        draw_trace(painter, reversed(visible), self.bridge, self.interval, position)
        painter.end()
