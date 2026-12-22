"""Register verified samples from a frozen DYNO-200 reading."""

import cv2
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from grip_force_analyzer.templates import load_templates, register, slot_labels, template_root


class TemplatePage(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.live = self.frozen = None
        self.history = []
        layout = QVBoxLayout(self)
        heading = QLabel("DYNO-200 숫자 등록")
        heading.setStyleSheet("font-size: 20px; font-weight: 600")
        layout.addWidget(heading)
        layout.addWidget(QLabel("숫자가 선명할 때 화면을 정지하고 각 자리를 확인한 뒤 실제 LCD 값을 입력하세요."))
        images = QHBoxLayout()
        layout.addLayout(images)
        self.lcd = QLabel()
        self.lcd.setFixedSize(360, 160)
        self.lcd.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lcd.setStyleSheet("background: #111827; color: #cbd5e1")
        images.addWidget(self.lcd)
        self.cells, self.names = [], []
        grid = QGridLayout()
        images.addLayout(grid)
        for i in range(4):
            cell, name = QLabel(), QLabel()
            cell.setFixedSize(72, 126)
            cell.setStyleSheet("background: black")
            for row, label in enumerate((cell, name)):
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                grid.addWidget(label, row, i)
            self.cells.append(cell)
            self.names.append(name)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.freeze = QPushButton("화면 정지")
        self.freeze.clicked.connect(self.toggle)
        self.mode = QComboBox()
        self.mode.addItem("조명 켜짐", "lit")
        self.mode.addItem("조명 꺼짐", "unlit")
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("예시 5.20 또는 16.45")
        self.answer.textChanged.connect(self.label_cells)
        self.answer.returnPressed.connect(self.save)
        self.save_button = QPushButton("숫자 등록")
        self.save_button.clicked.connect(self.save)
        self.undo = QPushButton("마지막 등록 취소")
        self.undo.clicked.connect(self.exclude)
        self.undo.setEnabled(False)
        for widget in (self.freeze, self.mode, self.answer, self.save_button, self.undo):
            actions.addWidget(widget)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.counts = QGridLayout()
        layout.addLayout(self.counts)
        self.totals = {}
        for i in range(10):
            self.counts.addWidget(QLabel(str(i)), 0, i+1)
        for row, mode in enumerate(("lit", "unlit"), 1):
            self.counts.addWidget(QLabel("조명 켜짐" if row == 1 else "조명 꺼짐"), row, 0)
            for i in range(10):
                label = QLabel()
                self.totals[mode, str(i)] = label
                self.counts.addWidget(label, row, i+1)
        path = QLabel(str(template_root()))
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path.setWordWrap(True)
        layout.addWidget(path)
        layout.addStretch()
        self.refresh_counts()
        self.resume()

    def refresh_counts(self):
        bank = load_templates()
        for (mode, digit), label in self.totals.items():
            count = len(bank[mode].get(digit, []))
            label.setText(str(count) if count else "—")

    def showEvent(self, event):
        super().showEvent(event)
        if self.frozen is None:
            self.display(self.live)

    def update_live(self, debug):
        self.live = debug if debug and debug.get("cells") is not None else None
        if self.frozen is None and self.isVisible():
            self.display(self.live)

    def display(self, sample):
        self.freeze.setEnabled(sample is not None)
        if sample is None:
            self.lcd.setText("DYNO-200을 선택하고 LCD를 카메라에 보여 주세요")
            for label in self.cells:
                label.clear()
            return
        self.mode.setCurrentIndex(self.mode.findData(sample["light"]))
        image = sample["images"]["ROI original"]
        self.lcd.setPixmap(QPixmap.fromImage(image).scaled(
            self.lcd.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        for label, cell in zip(self.cells, sample["cells"]):
            h, w = cell.shape
            image = QImage(cell.data, w, h, cell.strides[0], QImage.Format.Format_Grayscale8)
            label.setPixmap(QPixmap.fromImage(image).scaled(label.size(), Qt.AspectRatioMode.KeepAspectRatio))

    def label_cells(self):
        try:
            names = slot_labels(self.answer.text())
        except ValueError:
            names = "????"
        for label, digit in zip(self.names, names):
            label.setText("빈칸" if digit == " " else digit)
        self.save_button.setEnabled(self.frozen is not None and "?" not in names)

    def resume(self):
        self.frozen = None
        self.freeze.setText("화면 정지")
        self.answer.clear()
        self.answer.setEnabled(False)
        self.mode.setEnabled(False)
        self.label_cells()
        self.display(self.live)

    def toggle(self):
        if self.frozen is not None:
            self.resume()
            self.status.clear()
        elif self.live is not None:
            self.frozen = self.live
            self.freeze.setText("실시간 화면으로")
            self.mode.setEnabled(True)
            self.answer.setEnabled(True)
            self.answer.setFocus()
            self.status.setText("화면 정지됨 · 조명 상태와 숫자 위치를 확인하세요.")

    def save(self):
        if not self.save_button.isEnabled():
            return
        try:
            folder = register(self.frozen, self.answer.text(), self.mode.currentData())
        except (OSError, ValueError, cv2.error) as exc:
            self.status.setText(str(exc))
            return
        self.history.append(folder)
        self.undo.setEnabled(True)
        self.status.setText(f"등록 완료 · {self.answer.text()} kgf · {self.mode.currentText()}")
        self.resume()
        self.refresh_counts()
        self.changed.emit()

    def exclude(self):
        try:
            (self.history[-1] / "excluded").touch()
        except OSError as exc:
            self.status.setText(str(exc))
            return
        folder = self.history.pop()
        self.undo.setEnabled(bool(self.history))
        self.status.setText(f"등록 취소 · {folder.name} 원본은 유지됩니다.")
        self.refresh_counts()
        self.changed.emit()
