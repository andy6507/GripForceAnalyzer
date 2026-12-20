"""Initial application window and experiment workflow scaffold."""

from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from grip_force_analyzer.camera import CameraScanThread, CameraThread
from grip_force_analyzer.ocr import OcrWorker


class VideoPreview(QWidget):
    roi_selected = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(205)
        self.setStyleSheet("background: #111827; border-radius: 6px;")
        self._image = QImage()
        self._roi = None
        self._selecting = False
        self._drag_start = None
        self._drag_end = None
        self._image_rect = None

    def set_frame(self, image: QImage) -> None:
        self._image = image
        self.update()

    def set_roi(self, roi) -> None:
        self._roi = roi
        self._selecting = False
        self.unsetCursor()
        self.update()

    def begin_roi_selection(self) -> None:
        self._selecting = True
        self._drag_start = None
        self._drag_end = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def _image_rectangle(self):
        if self._image.isNull():
            return None
        size = self._image.size()
        scaled = size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        left = (self.width() - scaled.width()) / 2
        top = (self.height() - scaled.height()) / 2
        return left, top, scaled.width(), scaled.height()

    def _to_frame_point(self, point):
        rect = self._image_rectangle()
        if rect is None:
            return None
        left, top, width, height = rect
        if not (left <= point.x() <= left + width and top <= point.y() <= top + height):
            return None
        x = round((point.x() - left) * self._image.width() / width)
        y = round((point.y() - top) * self._image.height() / height)
        return x, y

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111827"))
        rect = self._image_rectangle()
        if rect is not None:
            left, top, width, height = rect
            target = self._image.scaled(
                round(width), round(height), Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawImage(round(left), round(top), target)
            roi = self._roi
            if roi is not None:
                x, y, roi_width, roi_height = roi
                scale_x = width / self._image.width()
                scale_y = height / self._image.height()
                painter.setPen(QPen(QColor("#22c55e"), 2))
                painter.drawRect(
                    round(left + x * scale_x), round(top + y * scale_y),
                    round(roi_width * scale_x), round(roi_height * scale_y),
                )
            if self._selecting and self._drag_start and self._drag_end:
                painter.setPen(QPen(QColor("#facc15"), 2, Qt.PenStyle.DashLine))
                painter.drawRect(self._drag_start.x(), self._drag_start.y(),
                                 self._drag_end.x() - self._drag_start.x(),
                                 self._drag_end.y() - self._drag_start.y())
        else:
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Camera preview")
        painter.end()

    def mousePressEvent(self, event) -> None:
        if self._selecting and event.button() == Qt.MouseButton.LeftButton:
            point = self._to_frame_point(event.position())
            if point is not None:
                self._drag_start = event.position().toPoint()
                self._drag_end = self._drag_start
                self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._selecting and self._drag_start is not None:
            point = self._to_frame_point(event.position())
            if point is not None:
                self._drag_end = event.position().toPoint()
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if not self._selecting or self._drag_start is None:
            return
        start = self._to_frame_point(self._drag_start)
        end = self._to_frame_point(event.position())
        self._selecting = False
        self.unsetCursor()
        if start is not None and end is not None:
            x, right = sorted((start[0], end[0]))
            y, bottom = sorted((start[1], end[1]))
            if right - x >= 8 and bottom - y >= 8:
                roi = (x, y, right - x, bottom - y)
                self._roi = roi
                self.roi_selected.emit(roi)
        self._drag_start = None
        self._drag_end = None
        self.update()


class MainWindow(QMainWindow):
    """Main window for the staged GripForceAnalyzer application."""

    request_ocr = Signal(object, object, int)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("GripForceAnalyzer")
        self.resize(1120, 760)
        self.setMinimumSize(900, 620)
        self.camera_thread: CameraThread | None = None
        self.scan_thread: CameraScanThread | None = None
        self.ocr_thread: QThread | None = None
        self.ocr_worker: OcrWorker | None = None
        self.ocr_roi = None
        self.ocr_ready = False
        self.ocr_busy = False
        self.roi_generation = 0
        self.latest_ocr_result = None
        self.ocr_timer = QTimer(self)
        self.ocr_timer.setInterval(1000)
        self.ocr_timer.timeout.connect(self._request_ocr)

        tabs = QTabWidget()
        tabs.addTab(self._build_collection_page(), "Data collection")
        tabs.addTab(self._build_analysis_page(), "Analysis")
        self.setCentralWidget(tabs)

        self.refresh_cameras()

        status = QStatusBar()
        status.showMessage("Ready · Phase 3: LCD OCR")
        self.setStatusBar(status)

    def _build_collection_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        heading = QLabel("Grip force experiment")
        heading.setStyleSheet("font-size: 22px; font-weight: 600;")
        subtitle = QLabel(
            "Capture synchronized dynamometer and FSR measurements. "
            "Device controls will be enabled as each hardware stage is implemented."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #64748b;")
        layout.addWidget(heading)
        layout.addWidget(subtitle)

        device_row = QHBoxLayout()
        device_row.addWidget(self._camera_panel(), 1)
        device_row.addWidget(self._arduino_panel(), 1)
        layout.addLayout(device_row, 3)

        graph = QGroupBox("Live measurements")
        graph_layout = QVBoxLayout(graph)
        graph_note = QLabel(
            "Time-series plot will show dynamometer (kgf), FSR1 and FSR2 "
            "(sensor output; not calibrated to kgf)."
        )
        graph_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        graph_note.setWordWrap(True)
        graph_note.setStyleSheet("color: #64748b; padding: 16px;")
        graph_layout.addWidget(graph_note)
        layout.addWidget(graph, 2)

        controls = QGroupBox("Measurement")
        control_layout = QHBoxLayout(controls)
        self.start_button = QPushButton("Start measurement")
        self.pause_button = QPushButton("Pause")
        self.stop_button = QPushButton("Stop and save CSV")
        for button in (self.start_button, self.pause_button, self.stop_button):
            button.setEnabled(False)
        control_layout.addWidget(self.start_button)
        control_layout.addWidget(self.pause_button)
        control_layout.addWidget(self.stop_button)
        control_layout.addStretch(1)
        self.elapsed_label = QLabel("Elapsed: 00:00:00")
        self.count_label = QLabel("Rows: 0")
        control_layout.addWidget(self.elapsed_label)
        control_layout.addWidget(self.count_label)
        layout.addWidget(controls)
        return page

    def _camera_panel(self) -> QGroupBox:
        box = QGroupBox("Dynamometer camera / OCR")
        layout = QGridLayout(box)
        layout.addWidget(QLabel("Camera"), 0, 0)
        self.camera_selector = QComboBox()
        layout.addWidget(self.camera_selector, 0, 1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_cameras)
        layout.addWidget(self.refresh_button, 0, 2)
        self.connect_camera_button = QPushButton("Connect")
        self.connect_camera_button.clicked.connect(self.connect_camera)
        layout.addWidget(self.connect_camera_button, 0, 3)
        self.disconnect_camera_button = QPushButton("Disconnect")
        self.disconnect_camera_button.setEnabled(False)
        self.disconnect_camera_button.clicked.connect(self.disconnect_camera)
        layout.addWidget(self.disconnect_camera_button, 0, 4)

        self.camera_preview = VideoPreview()
        self.camera_preview.roi_selected.connect(self._roi_selected)
        layout.addWidget(self.camera_preview, 1, 0, 1, 5)
        self.camera_status = QLabel("Searching…")
        self.camera_status.setStyleSheet("color: #b45309;")
        layout.addWidget(QLabel("Status"), 2, 0)
        layout.addWidget(self.camera_status, 2, 1, 1, 4)

        self.ocr_value = QLabel("— kgf")
        self.ocr_value.setStyleSheet("font-size: 24px; font-weight: 600;")
        layout.addWidget(QLabel("Dynamometer reading"), 3, 0)
        layout.addWidget(self.ocr_value, 3, 1)
        self.ocr_confidence = QLabel("OCR confidence: —")
        layout.addWidget(self.ocr_confidence, 3, 2, 1, 3)
        self.ocr_status = QLabel("Waiting for camera and LCD area")
        layout.addWidget(QLabel("OCR status"), 4, 0)
        layout.addWidget(self.ocr_status, 4, 1, 1, 4)
        self.roi_button = QPushButton("Select LCD area")
        self.roi_button.setEnabled(False)
        self.roi_button.clicked.connect(self.camera_preview.begin_roi_selection)
        layout.addWidget(self.roi_button, 5, 0, 1, 2)
        self.reset_roi_button = QPushButton("Reset area")
        self.reset_roi_button.setEnabled(False)
        self.reset_roi_button.clicked.connect(self.reset_roi)
        layout.addWidget(self.reset_roi_button, 5, 2)
        layout.addWidget(QLabel("OCR interval"), 5, 3)
        self.ocr_interval = QComboBox()
        self.ocr_interval.addItem("0.5 s", 500)
        self.ocr_interval.addItem("1 s", 1000)
        self.ocr_interval.addItem("2 s", 2000)
        self.ocr_interval.setCurrentIndex(1)
        self.ocr_interval.currentIndexChanged.connect(self._update_ocr_interval)
        layout.addWidget(self.ocr_interval, 5, 4)
        return box

    def refresh_cameras(self) -> None:
        if self.scan_thread is not None and self.scan_thread.isRunning():
            return
        self.camera_status.setText("Searching…")
        self.refresh_button.setEnabled(False)
        self.connect_camera_button.setEnabled(False)
        self.scan_thread = CameraScanThread(self)
        self.scan_thread.devices_found.connect(self._show_cameras)
        self.scan_thread.finished.connect(self._scan_finished)
        self.scan_thread.start()

    def _show_cameras(self, devices: list) -> None:
        self.camera_selector.clear()
        for index, name in devices:
            self.camera_selector.addItem(name, index)
        if devices:
            self.camera_status.setText(f"Disconnected · {len(devices)} camera(s) found")
        else:
            self.camera_selector.addItem("No cameras found")
            self.camera_status.setText("Disconnected · no cameras found")

    def _scan_finished(self) -> None:
        self.refresh_button.setEnabled(True)
        self.connect_camera_button.setEnabled(self.camera_selector.currentData() is not None)

    def connect_camera(self) -> None:
        device_index = self.camera_selector.currentData()
        if device_index is None or self.camera_thread is not None:
            return
        self.camera_status.setText(f"Connecting to Camera {device_index}…")
        self.connect_camera_button.setEnabled(False)
        self.camera_thread = CameraThread(device_index)
        self.camera_thread.frame_ready.connect(self._show_frame)
        self.camera_thread.connected.connect(self._camera_connected)
        self.camera_thread.failed.connect(self._camera_failed)
        self.camera_thread.finished.connect(self._camera_finished)
        self.camera_thread.start()

    def _show_frame(self, image: QImage) -> None:
        self.camera_preview.set_frame(image)

    def _camera_connected(self) -> None:
        self.camera_status.setText("Connected")
        self.camera_status.setStyleSheet("color: #15803d;")
        self.disconnect_camera_button.setEnabled(True)
        self.refresh_button.setEnabled(False)
        self.roi_button.setEnabled(True)

    def _camera_failed(self, message: str) -> None:
        self.camera_status.setText("Disconnected · error")
        self.camera_status.setStyleSheet("color: #b91c1c;")
        QMessageBox.warning(self, "Camera error", message)

    def _camera_finished(self) -> None:
        self.ocr_timer.stop()
        self.camera_thread = None
        self.disconnect_camera_button.setEnabled(False)
        self.refresh_button.setEnabled(True)
        self.connect_camera_button.setEnabled(self.camera_selector.currentData() is not None)
        if self.camera_status.text() == "Connected":
            self.camera_status.setText("Disconnected")
            self.camera_status.setStyleSheet("color: #b45309;")
            self.camera_preview.set_frame(QImage())
        self.roi_button.setEnabled(False)
        self.reset_roi()

    def disconnect_camera(self) -> None:
        if self.camera_thread is not None and self.camera_thread.isRunning():
            self.camera_status.setText("Disconnecting…")
            self.camera_thread.requestInterruption()
            self.camera_thread.wait()

    def _roi_selected(self, roi) -> None:
        self.roi_generation += 1
        self.ocr_roi = roi
        self.reset_roi_button.setEnabled(True)
        if self.ocr_ready:
            self._begin_ocr_polling()
        else:
            self.ocr_status.setText("Loading OCR model…")
            self._start_ocr_worker()

    def reset_roi(self) -> None:
        self.roi_generation += 1
        self.ocr_timer.stop()
        self.ocr_roi = None
        self.camera_preview.set_roi(None)
        self.ocr_value.setText("— kgf")
        self.ocr_confidence.setText("OCR confidence: —")
        self.latest_ocr_result = None
        self.reset_roi_button.setEnabled(False)
        if self.ocr_status is not None:
            self.ocr_status.setText("Select the LCD number area" if self.camera_thread else "Waiting for camera and LCD area")

    def _start_ocr_worker(self) -> None:
        if self.ocr_thread is not None:
            return
        self.ocr_thread = QThread(self)
        self.ocr_worker = OcrWorker()
        self.ocr_worker.moveToThread(self.ocr_thread)
        self.ocr_thread.finished.connect(self.ocr_worker.deleteLater)
        self.ocr_thread.started.connect(self.ocr_worker.initialize)
        self.request_ocr.connect(self.ocr_worker.recognize)
        self.ocr_worker.ready.connect(self._ocr_initialized)
        self.ocr_worker.failed.connect(self._ocr_failed)
        self.ocr_worker.result_ready.connect(self._ocr_result_received)
        self.ocr_thread.start()

    @Slot()
    def _ocr_initialized(self) -> None:
        self.ocr_ready = True
        if self.ocr_roi is not None:
            self._begin_ocr_polling()

    def _ocr_failed(self, message: str) -> None:
        self.ocr_status.setText("OCR unavailable")
        self.ocr_value.setText("— kgf")
        self.ocr_confidence.setText("OCR confidence: —")
        QMessageBox.warning(self, "OCR error", message)

    def _begin_ocr_polling(self) -> None:
        self.ocr_timer.setInterval(int(self.ocr_interval.currentData()))
        self.ocr_status.setText("OCR active · waiting for a valid reading")
        self.ocr_timer.start()

    def _update_ocr_interval(self) -> None:
        if self.ocr_timer.isActive():
            self.ocr_timer.setInterval(int(self.ocr_interval.currentData()))

    @Slot()
    def _request_ocr(self) -> None:
        if (self.camera_thread is None or self.ocr_roi is None
                or not self.ocr_ready or self.ocr_busy):
            return
        frame = self.camera_thread.latest_frame()
        if frame is None:
            self.ocr_status.setText("Waiting for camera frame")
            return
        self.ocr_busy = True
        self.request_ocr.emit(frame, self.ocr_roi, self.roi_generation)

    @Slot(object, float, float, str, str, int)
    def _ocr_result_received(self, value, confidence: float, monotonic_time: float,
                             timestamp: str, message: str, generation: int) -> None:
        self.ocr_busy = False
        if generation != self.roi_generation or self.ocr_roi is None:
            return
        is_valid = value is not None
        self.latest_ocr_result = {
            "value": value,
            "confidence": confidence,
            "monotonic_time": monotonic_time,
            "timestamp": timestamp,
            "valid": is_valid,
        }
        self.ocr_value.setText(f"{value:g} kgf" if is_valid else "— kgf")
        self.ocr_confidence.setText(
            f"OCR confidence: {confidence:.0%}" if confidence > 0 else "OCR confidence: —"
        )
        self.ocr_status.setText(message)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.ocr_timer.stop()
        if self.camera_thread is not None and self.camera_thread.isRunning():
            self.camera_thread.requestInterruption()
            self.camera_thread.wait()
        if self.scan_thread is not None and self.scan_thread.isRunning():
            self.scan_thread.requestInterruption()
            self.scan_thread.wait()
        if self.ocr_thread is not None and self.ocr_thread.isRunning():
            self.ocr_thread.quit()
            self.ocr_thread.wait()
        event.accept()

    def _arduino_panel(self) -> QGroupBox:
        box = QGroupBox("Arduino / FSR sensors")
        layout = QGridLayout(box)
        layout.addWidget(QLabel("COM port"), 0, 0)
        self.port_selector = QComboBox()
        self.port_selector.addItem("Port selection (Phase 4)")
        self.port_selector.setEnabled(False)
        layout.addWidget(self.port_selector, 0, 1)
        self.baud_selector = QComboBox()
        self.baud_selector.addItems(["115200", "9600", "57600", "230400"])
        self.baud_selector.setEnabled(False)
        layout.addWidget(self.baud_selector, 0, 2)
        connect = QPushButton("Connect")
        connect.setEnabled(False)
        layout.addWidget(connect, 0, 3)

        self.arduino_status = QLabel("Disconnected")
        self.arduino_status.setStyleSheet("color: #b45309;")
        layout.addWidget(QLabel("Status"), 1, 0)
        layout.addWidget(self.arduino_status, 1, 1, 1, 3)

        values = (("FSR1", "—"), ("FSR2", "—"), ("TOTAL", "—"))
        for row, (name, value) in enumerate(values, start=2):
            layout.addWidget(QLabel(name), row, 0)
            reading = QLabel(value)
            reading.setStyleSheet("font-size: 20px; font-weight: 600;")
            layout.addWidget(reading, row, 1)
        note = QLabel("Sensor output units depend on the current Arduino calculation.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748b;")
        layout.addWidget(note, 5, 0, 1, 4)
        return box

    def _build_analysis_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("Measurement analysis")
        title.setStyleSheet("font-size: 22px; font-weight: 600;")
        note = QLabel(
            "Correlation, regression, validation metrics and plots will be added "
            "after synchronized data collection is available. FSR values will "
            "require calibration against the dynamometer reference."
        )
        note.setWordWrap(True)
        note.setAlignment(Qt.AlignmentFlag.AlignTop)
        note.setStyleSheet("color: #475569; padding-top: 8px;")
        layout.addWidget(title)
        layout.addWidget(note)
        layout.addStretch(1)
        return page
