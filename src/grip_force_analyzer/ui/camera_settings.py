"""Non-modal controls for the currently connected webcam."""

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QPushButton, QSpinBox, QVBoxLayout,
)


class CameraSettings(QDialog):
    threshold_changed = Signal(int)

    def __init__(self, camera, device, parent):
        super().__init__(parent)
        self.setWindowTitle("카메라 설정")
        self.camera = camera
        self.profile = QSettings()
        self.profile.beginGroup(f"Webcam/{device}")
        self.baseline = {}
        layout = QVBoxLayout(self)
        self.preview = QLabel("LCD 화면 대기 중")
        self.preview.setFixedSize(360, 120)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background: #111827; color: #cbd5e1")
        layout.addWidget(self.preview)
        form = QFormLayout()
        layout.addLayout(form)
        self.size_box = QComboBox()
        form.addRow("해상도", self.size_box)
        self.controls = {}
        self.names = {"Auto focus":"자동 초점", "Focus":"초점", "Auto exposure":"자동 노출",
                      "Exposure":"노출", "Brightness":"밝기", "Contrast":"대비"}
        for name in self.names:
            if name.startswith("Auto"):
                field = QCheckBox()
                field.toggled.connect(self._update_manual)
            else:
                field = QDoubleSpinBox()
                field.setRange(-10000, 10000)
                field.setDecimals(2)
            self.controls[name] = field
            form.addRow(self.names[name], field)
        self.threshold = QSpinBox()
        self.threshold.setRange(0, 255)
        self.threshold.setSpecialValueText("자동 (오츠)")
        self.threshold.valueChanged.connect(self.threshold_changed.emit)
        form.addRow("LCD 이진화 기준값", self.threshold)
        self.status = QLabel()
        self.status.setFixedWidth(360)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for title, callback in (("새로고침", self.reload), ("불러오기", self.load),
                                ("설정 저장", self.save), ("적용", self.apply)):
            button = QPushButton(title)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        camera.settings_ready.connect(self._received)
        self.reload()

    def show_crop(self, image):
        if image is None:
            self.preview.setText("LCD 화면 대기 중")
        else:
            self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def _update_manual(self):
        for name in ("Focus", "Exposure"):
            self.controls[name].setEnabled(
                not self.controls["Auto " + name.lower()].isChecked())

    def _request(self, changes):
        self.setEnabled(False)
        self.status.setText("설정을 불러오는 중…")
        self.camera.settings_requests.put(changes)

    def reload(self):
        self._request({})

    def _received(self, values, rejected):
        self.setEnabled(True)
        self.size_box.clear()
        width, height = int(values["Width"] or 0), int(values["Height"] or 0)
        sizes = [(width, height), (640, 480), (1280, 720), (1920, 1080)]
        for w, h in dict.fromkeys(sizes):
            self.size_box.addItem(f"{w} × {h}", (w, h))
        for name, field in self.controls.items():
            value = values[name] or 0
            if isinstance(field, QCheckBox):
                field.setChecked(value >= .5)
            else:
                field.setValue(value)
        self._update_manual()
        self.baseline = self._values()
        self.status.setText("적용하지 못한 항목 · " + ", ".join(self.names.get(k, k) for k in rejected) if rejected
                            else "장치가 지원하지 않는 항목은 0으로 표시될 수 있습니다.")

    def _values(self):
        width, height = self.size_box.currentData()
        values = {"Width": width, "Height": height}
        for name, field in self.controls.items():
            if isinstance(field, QCheckBox):
                values[name] = int(field.isChecked())
            elif field.isEnabled():
                values[name] = field.value()
        return values

    def apply(self):
        values = self._values()
        changes = {k: v for k, v in values.items() if self.baseline.get(k) != v}
        if "Width" in changes or "Height" in changes:
            changes.update(Width=values["Width"], Height=values["Height"])
        self._request(changes)

    def save(self):
        self.profile.setValue("preset", dict(self._values(), threshold=self.threshold.value()))
        self.status.setText("현재 카메라 설정을 저장했습니다.")

    def load(self):
        values = self.profile.value("preset")
        if not values:
            self.status.setText("저장된 카메라 설정이 없습니다.")
            return
        self.threshold.setValue(values["threshold"])
        size = (values["Width"], values["Height"])
        index = self.size_box.findText(f"{size[0]} × {size[1]}")
        if index < 0:
            self.size_box.addItem(f"{size[0]} × {size[1]}", size)
            index = self.size_box.count() - 1
        self.size_box.setCurrentIndex(index)
        for name, field in self.controls.items():
            if isinstance(field, QCheckBox):
                field.setChecked(bool(values[name]))
            elif name in values:
                field.setValue(values[name])
        self.status.setText("설정을 불러왔습니다. 적용을 눌러 반영하세요.")
