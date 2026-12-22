"""A single user-delimited squeeze, independent of the OCR image recorder."""

import csv
from datetime import datetime
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..changes import changes, pearson


class ChangeScatter(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(180)
        self.pairs = []
        self.axis = ""

    def paintEvent(self, event):
        p = QPainter(self)
        if not self.pairs:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "비교할 변화량이 없습니다")
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width()-130, self.height()-58
        xs, ys = zip(*self.pairs)
        xlim = max(.01, max(map(abs, xs))) * 1.08
        ylim = max(.01, max(map(abs, ys))) * 1.08
        p.translate(76+w/2, 24+h/2)
        p.setPen(QPen(QColor(128, 140, 150, 140), 1))
        p.drawRect(-w//2, -h//2, w, h)
        p.drawLine(-w//2, 0, w//2, 0)
        p.drawLine(0, -h//2, 0, h//2)
        p.setPen(self.palette().text().color())
        p.drawText(-w//2, -h//2-6, "악력 변화량 (kgf)")
        p.drawText(-90, h//2+21, self.axis)
        for sign in (-1, 1):
            p.drawText(sign*w//2-22, h//2+21, f"{sign*xlim:.2f}")
            p.drawText(-w//2-66, -sign*h//2+4, f"{sign*ylim:.2f}")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(21, 157, 171, 175))
        for x, y in self.pairs:
            p.drawEllipse(QPointF(x*w/(2*xlim), -y*h/(2*ylim)), 4, 4)


class A0Timeline(QWidget):
    """Two independent scales and a common time origin for matched readings."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.setMinimumHeight(200)

    def paintEvent(self, event):
        p = QPainter(self)
        if not self.rows:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "비교할 기록이 없습니다")
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        duration = max(.01, self.rows[-1]["time_s"])
        width, height = self.width()-128, (self.height()-64)/2
        for i, (key, unit, color) in enumerate((("grip_kgf", "악력 (kgf)", "#4285da"),
                                                ("adc1", "A0 (ADC)", "#159dab"))):
            top = 12+i*(height+18)
            maximum = max(1, max((r[key] for r in self.rows if r[key] is not None), default=0))
            p.setPen(self.palette().text().color())
            p.drawText(5, int(top+height/2), unit)
            p.drawText(75, int(top+6), f"{maximum:g}")
            p.drawText(90, int(top+height), "0")
            p.setPen(QColor(128, 140, 150, 110))
            for j in range(5):
                x = int(110+width*j/4)
                p.drawLine(x, int(top), x, int(top+height))
            p.drawLine(110, int(top+height), int(110+width), int(top+height))
            p.setPen(QPen(QColor(color), 2))
            prev = None
            for row in self.rows:
                if row[key] is None:
                    prev = None
                    continue
                pos = QPointF(110+width*row["time_s"]/duration, top+height*(1-row[key]/maximum))
                if prev is not None and 0 < row["interval_s"] <= .18:
                    p.drawLine(prev, pos)
                p.drawEllipse(pos, 2, 2)
                prev = pos
        p.setPen(self.palette().text().color())
        p.drawText(5, self.height()-5, "경과 시간")
        for j in range(5):
            p.drawText(int(85+width*j/4), self.height()-5, f"{duration*j/4:.2f}초")


class ChangesPage(QWidget):
    def __init__(self):
        super().__init__()
        self.samples, self.frames = [], []
        self.start_time = self.stop_time = None
        self.count = 3
        self.saved = True
        layout = QVBoxLayout(self)
        note = QLabel("실시간 측정 탭에서 센서 비교를 시작하세요. "
                      "손을 놓기 전에 종료하거나 아래에서 최대값 유지 구간을 제외하세요. "
                      "센서 수신 시각 기준 ±150 ms 이내의 가장 가까운 영상을 연결합니다. 빈칸은 결측값입니다.")
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.mode = QComboBox()
        self.mode.addItems(["ADC 변화량", "계산값 변화량 (미보정)"])
        controls.addWidget(self.mode)
        self.sensor = QComboBox()
        self.sensor.addItems(["FSR1", "FSR2", "FSR3", "sum"])
        controls.addWidget(self.sensor)
        self.sensor.currentIndexChanged.connect(self.draw_scatter)
        self.begin, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for title, spin in (("시작", self.begin), ("종료", self.end)):
            spin.setRange(0, 86400)
            spin.setDecimals(3)
            spin.setSingleStep(.5)
            spin.setSuffix("초")
            controls.addWidget(QLabel(title))
            controls.addWidget(spin)
            spin.editingFinished.connect(self.render)
        self.mode.currentIndexChanged.connect(self.render)
        controls.addStretch()
        self.export = QPushButton("비교 기록 저장")
        self.export.clicked.connect(self.save)
        controls.addWidget(self.export)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.scatter = ChangeScatter()
        self.graphs = QTabWidget()
        self.timeline = A0Timeline()
        self.graphs.addTab(self.scatter, "변화량 산점도")
        self.graphs.addTab(self.timeline, "악력과 A0 · 센서 수신 시각 기준")
        self.graphs.setTabVisible(1, False)
        layout.addWidget(self.graphs, 1)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.render()

    @property
    def active(self):
        return self.start_time is not None and self.stop_time is None

    def start(self, count):
        if not self.saved and QMessageBox.question(
                self, "저장하지 않은 비교 기록", "저장하지 않은 비교 기록을 버리고 새로 시작할까요?"
        ) != QMessageBox.StandardButton.Yes:
            return False
        self.samples.clear()
        self.frames.clear()
        self.start_time, self.stop_time = perf_counter(), None
        self.count = count
        self.sensor.blockSignals(True)
        self.sensor.clear()
        self.sensor.addItems([f"FSR{i+1}" for i in range(count)] + (["sum"] if count > 1 else []))
        self.sensor.blockSignals(False)
        self.mode.setEnabled(count > 1)
        if count == 1:
            self.mode.setCurrentIndex(0)
        self.graphs.setTabVisible(1, count == 1)
        self.graphs.setCurrentIndex(1 if count == 1 else 0)
        self.begin.setValue(0)
        self.render()
        return True

    def add_sample(self, sample):
        if self.active and sample.received >= self.start_time:
            self.samples.append(sample)
            self.saved = False

    def includes(self, received):
        return self.start_time is not None and self.start_time <= received and (
            self.active or received <= self.stop_time)

    def add_frame(self, row):
        if self.includes(row["received_monotonic"]):
            self.frames.append(row)
            self.saved = False
            if not self.active:
                self.render()

    def stop(self):
        self.stop_time = perf_counter()
        duration = self.samples[-1].received-self.samples[0].received if self.samples else 0
        self.end.setValue(duration+.0005)
        self.render()

    def selected(self):
        if not self.samples:
            return []
        return [s for s in self.samples if self.begin.value() <=
                s.received-self.samples[0].received <= self.end.value()]

    def render(self):
        self.export.setEnabled(not self.active and bool(self.samples or self.frames))
        self.table.setRowCount(0)
        self.rows = []
        self.timeline.rows = []
        self.timeline.update()
        self.draw_scatter()
        if self.active:
            self.summary.setText("기록 중 · 실시간 측정 탭에서 비교를 종료하면 변화량을 계산합니다.")
            return
        samples = self.selected()
        self.rows = changes(samples, self.frames, self.count, self.mode.currentIndex()==0)
        if not self.rows:
            self.summary.setText("이 구간에 센서 기록이 없습니다.")
            return
        keys = list(self.rows[0])[5:]
        if self.count == 1:
            self.timeline.rows = self.rows
            keys = ["FSR1"]
        headers = ["시각 (초)", "간격 (초)", "시차 (ms)", "악력 (kgf)", "Δ kgf"]
        headers += ["A0 (ADC)", "Δ ADC"] if self.count == 1 else ["Δ "+k for k in keys]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            for j, value in enumerate(row.values()):
                self.table.setItem(i, j, QTableWidgetItem("" if value is None else f"{value:.3f}"))
        summary = []
        for key in keys:
            r, n = pearson(self.rows, key)
            score = "—" if r is None else f"{r:+.3f}"
            title = "A0 ADC 변화량" if self.count == 1 else key
            summary.append(f"{title} {score} (n={n})")
        self.summary.setText("악력 변화량과의 피어슨 상관계수    　" + "     ·     ".join(summary))
        self.draw_scatter()

    def draw_scatter(self):
        name = self.sensor.currentText()
        self.scatter.axis = f"{name}   {self.mode.currentText()}"
        self.scatter.pairs = [(r[name], r["delta_kgf"]) for r in self.rows
                              if r.get(name) is not None and r["delta_kgf"] is not None]
        self.scatter.update()

    def save(self):
        base = QFileDialog.getExistingDirectory(self, "원본과 변화량을 저장할 폴더")
        if not base:
            return
        self.render()
        folder = Path(base) / datetime.now().strftime("Comparison_%Y%m%d_%H%M%S_%f")
        try:
            folder.mkdir()
            fsr = []
            for s in self.samples:
                row = dict(timestamp=s.timestamp, received_monotonic=s.received, raw=s.raw)
                for i in range(3):
                    r = s.channels[i] if i<len(s.channels) else None
                    row[f"fsr{i+1}"] = r.text if r else None
                    row[f"adc{i+1}"] = r.adc if r else None
                    row[f"resistance{i+1}"] = r.ohms if r else None
                fsr.append(row)
            for name, rows in (("fsr", fsr), ("ocr", self.frames),
                               ("changes_adc" if self.mode.currentIndex()==0 else "changes_estimate", self.rows)):
                if rows:
                    with (folder / (name+".csv")).open("x", encoding="utf-8-sig", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                        writer.writeheader()
                        writer.writerows(rows)
        except OSError as exc:
            QMessageBox.warning(self, "저장 실패", str(exc))
            return
        self.saved = True
        self.summary.setText(self.summary.text() + f"\n저장 위치 · {folder}")
