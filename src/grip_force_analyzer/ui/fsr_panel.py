"""UNO connection and recent sensor readings."""

from collections import deque
from math import ceil, floor

from PySide6.QtCore import QPointF, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QGroupBox, QLabel, QPushButton, QWidget

from ..arduino import PortScan, SerialReader
from ..fsr import total


COLORS = ("#159dab", "#db8728", "#9967dc")


class SensorPlot(QWidget):
    def __init__(self):
        super().__init__()
        self.points = deque()
        self.raw_adc = False
        self.auto_scale = True
        self.setMinimumHeight(96)

    def set_auto_scale(self, enabled):
        self.auto_scale = enabled
        self.update()

    def add(self, sample, count):
        self.raw_adc = len(sample.channels) == 1
        self.points.append((sample.received, [r.adc if self.raw_adc else r.value
                                              for r in sample.channels[:count]]))
        while self.points[0][0] < sample.received-10:
            self.points.popleft()
        self.update()

    def vertical_range(self):
        if self.raw_adc:
            if not self.auto_scale or not self.points:
                return 0, 1023
            values = [row[0] for _, row in self.points]
            low, high = min(values), max(values)
            span = max(20, high-low)
            margin = ceil((span-(high-low))/2 + span*.1)
            bottom = max(0, 5*floor((low-margin)/5))
            top = min(1023, 5*ceil((high+margin)/5))
            # Keep a minimum visible range near ADC saturation as well.
            top = max(top, 20)
            return min(bottom, top-20), top
        return 0, max(1, ceil(max(
            (v for _, row in self.points for v in row if v is not None), default=0)))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bottom, top = self.vertical_range()
        width, height = self.width()-68, self.height()-32
        p.setPen(self.palette().text().color())
        p.drawText(0, 14, str(top))
        p.drawText(0, height+12, str(bottom))
        p.drawText(44, self.height()-2, "−10초")
        p.drawText(self.width()-26, self.height()-2, "0초")
        p.setPen(QColor(128,140,150,90))
        for y in (10, 10+height//2, 10+height):
            p.drawLine(44,y,44+width,y)
        for i, color in enumerate(COLORS):
            p.setPen(QPen(QColor(color), 2))
            previous = None
            for t, row in self.points:
                if i >= len(row) or row[i] is None:
                    previous = None
                    continue
                fraction = (row[i]-bottom)/(top-bottom)
                pos = QPointF(44+width*(1+(t-self.points[-1][0])/10), 10+height*(1-fraction))
                if previous and t-previous[0] < (.18 if self.raw_adc else 1.25):
                    p.drawLine(previous[1], pos)
                p.drawEllipse(pos, 2, 2)
                previous = t, pos
        p.end()


class FsrPanel(QGroupBox):
    received = Signal(object)
    interrupted = Signal()

    def __init__(self):
        super().__init__("Arduino 압력 센서")
        self.reader = self.scan = self.latest = None
        self.error = ""
        grid = QGridLayout(self)
        self.ports = QComboBox()
        self.ports.setMinimumContentsLength(7)
        self.ports.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.baud = QComboBox()
        self.baud.addItems(["9600", "115200", "57600", "19200", "38400", "230400"])
        self.refresh = QPushButton("새로고침")
        self.refresh.clicked.connect(self.search)
        self.connect_button = QPushButton("연결")
        self.connect_button.clicked.connect(self.toggle)
        for i, widget in enumerate((self.ports, self.refresh, self.baud, self.connect_button)):
            grid.addWidget(widget, 0, i)
        self.status = QLabel("연결 안 됨")
        self.status.setWordWrap(True)
        grid.addWidget(self.status, 1, 0, 1, 4)
        self.headers = [QLabel(t) for t in ("센서", "계산값*", "ADC", "저항 (Ω)")]
        for i, label in enumerate(self.headers):
            grid.addWidget(label, 2, i)
        self.names = []
        self.rows = []
        for i, color in enumerate(COLORS):
            name = QLabel(f"FSR{i+1} · A{i}")
            self.names.append(name)
            name.setStyleSheet(f"color:{color}; font-weight:bold")
            grid.addWidget(name, 3+i, 0)
            cells = [QLabel("—") for _ in range(3)]
            self.rows.append(cells)
            for j, label in enumerate(cells, 1):
                grid.addWidget(label, 3+i, j)
        self.sum_label = QLabel("합계   —")
        grid.addWidget(self.sum_label, 6, 0, 1, 2)
        self.a2 = QCheckBox("A2 포함")
        self.a2.setChecked(True)
        self.a2.toggled.connect(self.reset)
        grid.addWidget(self.a2, 6, 2, 1, 2)
        self.plot = SensorPlot()
        self.auto_scale = QCheckBox("세로축 자동 확대")
        self.auto_scale.setChecked(True)
        self.auto_scale.setToolTip("최근 10초의 ADC 범위에 맞춰 확대합니다. 끄면 0~1023을 표시합니다.")
        self.auto_scale.toggled.connect(self.plot.set_auto_scale)
        grid.addWidget(self.auto_scale, 6, 0, 1, 4)
        grid.addWidget(self.plot, 7, 0, 1, 4)
        self.note = QLabel()
        self.note.setWordWrap(True)
        grid.addWidget(self.note, 8, 0, 1, 4)
        self.set_raw_mode(False)
        self.controls()
        self.search()

    def set_raw_mode(self, raw):
        self.raw_mode = raw
        self.plot.points.clear()
        self.plot.raw_adc = raw
        self.plot.update()
        for widget in (self.headers[1], self.headers[3], self.rows[0][0], self.rows[0][2],
                       self.sum_label, self.a2, *self.names[1:], *self.rows[1], *self.rows[2]):
            widget.setVisible(not raw)
        self.auto_scale.setVisible(raw)
        self.rows[0][1].setStyleSheet("font-size:24px; font-weight:bold; color:#159dab" if raw else "")
        self.note.setText("A0 원시 ADC (0~1023) · 최근 10초 · 보정 전 센서 출력입니다."
                          if raw else "* 보정 전 계산값입니다. -- 표시는 측정 범위 초과입니다.")

    def controls(self):
        idle = self.reader is None and self.scan is None
        for widget in (self.refresh, self.ports, self.baud):
            widget.setEnabled(idle)
        self.connect_button.setEnabled(self.reader is not None or (idle and self.ports.count()>0))
        self.connect_button.setText("연결 해제" if self.reader else "연결")

    def search(self):
        if self.reader or self.scan:
            return
        self.scan = PortScan()
        self.scan.found.connect(self.list_ports)
        self.scan.failed.connect(self.failure)
        self.scan.finished.connect(self.scan_done)
        self.controls()
        self.scan.start()

    def list_ports(self, ports):
        last = self.ports.currentData()
        self.ports.clear()
        for port in ports:
            self.ports.addItem(f"{port.device} · {port.description}", port.device)
        choices = [p.device for p in ports if p.vid in (0x1A86, 0x2341, 0x2A03)]
        if choices:
            self.ports.setCurrentIndex(self.ports.findData(last if last in choices else choices[0]))
        else:
            self.ports.setCurrentIndex(self.ports.findData(last))
        self.status.setText("COM 포트를 선택하세요" if ports else "USB 연결 후 새로고침을 누르세요")

    def scan_done(self):
        self.scan.deleteLater()
        self.scan = None
        self.controls()

    def toggle(self):
        if self.reader:
            self.reader.requestInterruption()
            self.connect_button.setEnabled(False)
            return
        if not self.ports.currentData():
            self.status.setText("Arduino의 COM 포트를 먼저 선택하세요")
            return
        self.reset()
        self.error = ""
        self.reader = SerialReader(self.ports.currentData(), int(self.baud.currentText()))
        self.reader.status.connect(self.notice)
        self.reader.failed.connect(self.failure)
        self.reader.sample.connect(self.display)
        self.reader.finished.connect(self.reader_done)
        self.status.setText("연결 중…")
        self.controls()
        self.reader.start()

    def reader_done(self):
        self.reader.deleteLater()
        self.reader = None
        self.reset()
        self.status.setText(self.error or "연결 안 됨")
        self.interrupted.emit()
        self.controls()

    def failure(self, error):
        self.error = f"연결 오류 · {error}"
        self.status.setText(self.error)

    def notice(self, message):
        self.status.setText(message)
        self.clear_values()

    def clear_values(self):
        self.latest = None
        self.sum_label.setText("합계   —")
        for row in self.rows:
            for label in row:
                label.setText("—")

    def reset(self):
        self.clear_values()
        self.set_raw_mode(False)

    def display(self, sample):
        raw = len(sample.channels) == 1
        if raw != self.raw_mode:
            self.interrupted.emit()
            self.set_raw_mode(raw)
        self.latest = sample
        channels = sample.channels[:3 if self.a2.isChecked() else 2]
        self.status.setText(f"연결됨 · {self.ports.currentData() or ''} · A0 단일 센서" if raw
                            else f"연결됨 · 센서 {len(channels)}개")
        for i, row in enumerate(self.rows):
            values = ("—", "—", "—")
            if i < len(channels):
                r = channels[i]
                values = (r.text or "—", str(r.adc), f"{r.ohms:,.1f}" if r.ohms is not None else "—")
            for label, value in zip(row, values):
                label.setText(value)
        amount = total(channels)
        self.sum_label.setText("합계   —" if amount is None else f"합계   {amount:.3f}")
        self.plot.add(sample, len(channels))
        self.received.emit(sample)

    def shutdown(self):
        for worker in (self.reader, self.scan):
            if worker:
                worker.requestInterruption()
                worker.wait()
