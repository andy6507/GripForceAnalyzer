"""Inspect a snapshot or captured session using camera receipt times."""

from bisect import bisect_left, bisect_right
from math import ceil, floor, isfinite

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QScrollBar, QVBoxLayout, QWidget,
)

from .live_plot import draw_trace


def session_points(rows):
    """Never infer time from frame numbers or replace missing readings with labels."""
    points = []
    for row in rows:
        t = float(row["received_monotonic"])
        value = float(row["value"]) if row["value"] else None
        if not isfinite(t) or (points and t < points[-1][0]):
            raise ValueError("Invalid camera time")
        if value is not None and not isfinite(value):
            raise ValueError("Invalid reading")
        points.append((t, value))
    return points


class TraceView(QWidget):
    range_changed = Signal()
    inspected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(610, 235)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.start_x = self.mouse_x = self.cursor = None
        self.bridge = False
        self.zero = False

    def load(self, points, interval):
        origin = points[0][0]
        self.samples = [(t-origin, value) for t, value in points]
        self.times = [t for t, _ in self.samples]
        self.duration = max(.1, self.times[-1])
        self.interval = interval
        self.reset()

    def reset(self):
        self.set_range(0., self.duration)

    def set_range(self, left, span):
        self.span = min(self.duration, max(.1, span))
        self.left = min(max(0., left), self.duration-self.span)
        self.first = bisect_left(self.times, self.left - 1e-9)
        self.stop = bisect_right(self.times, self.left+self.span + 1e-9)
        self.visible = self.samples[self.first:self.stop]
        values = [v for _, v in self.visible if v is not None]
        self.cursor = self.start_x = None
        self.inspected.emit("")
        self.low, self.high = 0., 1.
        if values:
            bottom, top = min(values), max(values)
            margin = max(.05, (top-bottom)*.12)
            self.low = 0. if self.zero else max(0., floor((bottom-margin)*100)/100)
            self.high = ceil((top+margin)*100)/100
        self.range_changed.emit()
        self.update()

    def area(self):
        return QRectF(68, 22, self.width()-106, self.height()-64)

    def fraction(self, x):
        return max(0., min(1., (x-self.area().left())/self.area().width()))

    def position(self, time, value):
        rect = self.area()
        return QPointF(rect.left()+(time-self.left)*rect.width()/self.span,
                       rect.bottom()-(value-self.low)*rect.height()/(self.high-self.low))

    def inspect(self, index):
        if self.first >= self.stop:
            return
        self.cursor = min(self.stop-1, max(self.first, index))
        t, v = self.samples[self.cursor]
        reading = "결측" if v is None else f"{v:.2f} kgf"
        text = f"#{self.cursor+1}     {t:.3f}초     {reading}"
        if self.cursor and v is not None:
            last_t, last_v = self.samples[self.cursor-1]
            if last_v is not None:
                text += f"     Δ {v-last_v:+.2f} kgf   ·   간격 {t-last_t:.3f}초"
        self.inspected.emit(text)
        self.update()

    def mouseMoveEvent(self, event):
        self.mouse_x = event.position().x()
        if self.start_x is not None:
            self.update()
        elif self.visible:
            time = self.left + self.fraction(self.mouse_x)*self.span
            i = bisect_left(self.times, time, self.first, self.stop)
            if i > self.first and (i == self.stop or time-self.times[i-1] <= self.times[i]-time):
                i -= 1
            self.inspect(i)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self.mouseMoveEvent(event)
            self.start_x = self.mouse_x

    def mouseReleaseEvent(self, event):
        if self.start_x is None:
            return
        x = event.position().x()
        a, b = sorted((self.fraction(self.start_x), self.fraction(x)))
        self.start_x = None
        if (b-a)*self.area().width() > 6:
            self.set_range(self.left+a*self.span, (b-a)*self.span)
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.reset()

    def wheelEvent(self, event):
        anchor = self.fraction(event.position().x())
        span = min(self.duration, max(.1, self.span * 1.4**(-event.angleDelta().y()/120)))
        self.set_range(self.left + anchor*(self.span-span), span)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = 1 if event.key() == Qt.Key.Key_Right else -1
            self.inspect(self.first if self.cursor is None else self.cursor + step)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.area()
        color = self.palette().text().color()
        grid = QColor(color)
        grid.setAlpha(38)
        for i in range(6):
            x = rect.left()+rect.width()*i/5
            y = rect.bottom()-rect.height()*i/5
            p.setPen(grid)
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(color)
            p.drawText(QRectF(x-40, rect.bottom()+6, 80, 20), Qt.AlignmentFlag.AlignCenter,
                       f"{self.left+self.span*i/5:.{3 if self.span < 1 else 2}f}초")
            p.drawText(QRectF(0, y-10, 59, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{self.low+(self.high-self.low)*i/5:.2f}")
        p.drawText(10, 13, "kgf")
        draw_trace(p, self.visible, self.bridge, self.interval, self.position,
                   3 if len(self.visible) < 100 else 1)
        if self.cursor is not None:
            t, v = self.samples[self.cursor]
            pos = self.position(t, self.low if v is None else v)
            p.setPen(QPen(color, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(pos.x(), rect.top()), QPointF(pos.x(), rect.bottom()))
            if v is not None:
                p.drawLine(QPointF(rect.left(), pos.y()), QPointF(rect.right(), pos.y()))
                p.setPen(QPen(color, 2))
                p.drawEllipse(pos, 6, 6)
        if self.start_x is not None:
            p.setClipRect(rect)
            p.fillRect(QRectF(self.start_x, rect.top(), self.mouse_x-self.start_x,
                              rect.height()).normalized(), QColor(21, 157, 171, 60))
        p.end()


class GraphDetail(QDialog):
    def __init__(self, parent, points, interval, *, live=None, title="측정 기록"):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setWindowTitle(f"그래프 상세 보기 · {title}")
        self.resize(960, 560)
        layout = QVBoxLayout(self)
        self.chart = TraceView()
        tools = QHBoxLayout()
        layout.addLayout(tools)
        if live is not None:
            refresh = QPushButton("최신 구간 불러오기")
            refresh.clicked.connect(lambda: self.chart.load(list(live.points), live.interval)
                                    if live.points else None)
            tools.addWidget(refresh)
        reset = QPushButton("전체 구간")
        reset.clicked.connect(self.chart.reset)
        tools.addWidget(reset)
        tools.addStretch()
        self.zero = QCheckBox("세로축 0부터")
        self.bridge = QCheckBox("0.25초 이하 빈 구간 연결 (주황색 점선)")
        self.bridge.setChecked(bool(live and live.bridge))
        self.chart.bridge = self.bridge.isChecked()
        for option in (self.zero, self.bridge):
            option.toggled.connect(self.options_changed)
            tools.addWidget(option)
        self.stats = QLabel()
        self.stats.setStyleSheet("font-size: 14px; font-weight: 600; padding: 6px")
        layout.addWidget(self.stats)
        layout.addWidget(self.chart, 1)
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.scroll.valueChanged.connect(lambda ms: self.chart.set_range(ms/1000, self.chart.span))
        layout.addWidget(self.scroll)
        self.status = QLabel()
        layout.addWidget(self.status)
        layout.addWidget(QLabel("드래그로 구간 확대 · 휠로 확대 및 축소 · 마우스 또는 ← → 키로 값 확인 · 두 번 눌러 초기화"))
        self.chart.inspected.connect(self.status.setText)
        self.chart.range_changed.connect(self.update_range)
        self.chart.load(points, interval)
        self.chart.setFocus()

    def options_changed(self):
        self.chart.zero = self.zero.isChecked()
        self.chart.bridge = self.bridge.isChecked()
        self.chart.set_range(self.chart.left, self.chart.span)

    def update_range(self):
        view = self.chart
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, round((view.duration-view.span)*1000))
        self.scroll.setPageStep(round(view.span*1000))
        self.scroll.setSingleStep(max(1, round(view.span*50)))
        self.scroll.setValue(round(view.left*1000))
        self.scroll.blockSignals(False)
        values = [v for _, v in view.visible if v is not None]
        text = f"구간 {view.span:.3f}초     ·     유효 {len(values)}/{len(view.visible)}"
        if values:
            text += f"     ·     최소 {min(values):.2f} kgf     ·     최대 {max(values):.2f} kgf"
            if len(values) > 1:
                text += f"     ·     Δ {values[-1]-values[0]:+.2f} kgf"
        else:
            text += "     ·     이 구간에 인식값이 없습니다"
        self.stats.setText(text)
