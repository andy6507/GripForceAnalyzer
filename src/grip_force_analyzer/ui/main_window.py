"""Initial application window and experiment workflow scaffold."""

from collections import deque
from datetime import datetime
from pathlib import Path
import json
from time import perf_counter

from PySide6.QtCore import QPointF, Qt, QThread, QTimer, Signal, Slot, QSettings
from PySide6.QtGui import QCloseEvent, QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QCheckBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from grip_force_analyzer.camera import CameraScanThread, CameraThread
from grip_force_analyzer.ocr import OcrWorker
from grip_force_analyzer.ui.camera_settings import CameraSettings
from grip_force_analyzer.dataset import SampleWriter
from grip_force_analyzer.ui.live_plot import LivePlot
from grip_force_analyzer.ui.graph_detail import GraphDetail
from grip_force_analyzer.ui.fsr_panel import FsrPanel
from grip_force_analyzer.ui.changes_page import ChangesPage
from grip_force_analyzer.ui.review import ReviewPage
from grip_force_analyzer.ui.template_page import TemplatePage


class VideoPreview(QWidget):
    roi_selected = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(205)
        self.setStyleSheet("background: #111827; border-radius: 6px;")
        self._image = QImage()
        self._roi = None
        self._outline = None
        self._selecting = False
        self._drag_start = None
        self._drag_end = None
        self.mirrored = True

    def set_mirrored(self, enabled):
        self.mirrored = enabled
        self._drag_start = self._drag_end = None
        QSettings().setValue("preview/mirror", enabled)
        self.update()

    def set_frame(self, image: QImage) -> None:
        self._image = image
        self.update()

    def set_roi(self, roi) -> None:
        self._roi = roi
        self._outline = None
        self._selecting = False
        self.unsetCursor()
        self.update()

    def show_detection(self, outline) -> None:
        if not self._selecting:
            self._outline = outline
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
        return (self._image.width() - x if self.mirrored else x), y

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
            painter.save()
            if self.mirrored:
                painter.translate(2 * round(left) + width, 0)
                painter.scale(-1, 1)
            painter.drawImage(round(left), round(top), target)
            roi = self._roi
            if self._outline:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(QColor("#22c55e"), 2))
                painter.drawPolygon(QPolygonF([
                    QPointF(round(left) + x * width / self._image.width(),
                            round(top) + y * height / self._image.height())
                    for x, y in self._outline
                ]))
            elif roi is not None:
                x, y, roi_width, roi_height = roi
                scale_x = width / self._image.width()
                scale_y = height / self._image.height()
                painter.setPen(QPen(QColor("#22c55e"), 2))
                painter.drawRect(
                    round(left + x * scale_x), round(top + y * scale_y),
                    round(roi_width * scale_x), round(roi_height * scale_y),
                )
            painter.restore()
            if self._selecting and self._drag_start and self._drag_end:
                painter.setPen(QPen(QColor("#facc15"), 2, Qt.PenStyle.DashLine))
                painter.drawRect(self._drag_start.x(), self._drag_start.y(),
                                 self._drag_end.x() - self._drag_start.x(),
                                 self._drag_end.y() - self._drag_start.y())
        else:
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "카메라 미리보기")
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


class OcrDebugDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("숫자 인식 과정")
        self.resize(900, 620)
        layout = QGridLayout(self)
        self.image_labels = {}
        for position, name in enumerate((
            "ROI original", "ROI enlarged", "CLAHE contrast", "Otsu binary"
        )):
            column = position % 2
            row = position // 2
            title = QLabel(("LCD 원본", "확대 영상", "대비 보정", "자동 이진화")[position])
            if name == "Otsu binary":
                self.binary_title = title
            title.setStyleSheet("font-weight: 600;")
            preview = QLabel("영상 없음")
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            preview.setMinimumSize(360, 190)
            preview.setMaximumSize(440, 240)
            preview.setStyleSheet("background: #111827; color: #cbd5e1;")
            layout.addWidget(title, row * 2, column)
            layout.addWidget(preview, row * 2 + 1, column)
            self.image_labels[name] = preview
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label, 4, 0, 1, 2)

    def set_debug(self, debug) -> None:
        self.binary_title.setText("수동 이진화" if debug.get("threshold") else "자동 이진화")
        images = debug.get("images", {})
        for name, label in self.image_labels.items():
            image = images.get(name)
            if image is None:
                label.setPixmap(QPixmap())
                label.setText("영상 없음")
                continue
            label.setText("")
            label.setPixmap(QPixmap.fromImage(image).scaled(
                label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))
        lines = [
            f"판독 결과 · {debug.get('message', '—')} "
            f"({debug.get('scale', '—')}배 확대)"
        ]
        for candidate in debug.get("candidates", []):
            value = candidate["value"]
            shown = f"{value:g}" if value is not None else "판독 보류"
            names = {"Digit CNN": "숫자 CNN", "LCD slots": "자리별 판독", "SSD Plus gray": "SSD Plus 흑백",
                     "SSD Plus binary": "SSD Plus 이진화", "Original": "원본", "CLAHE contrast": "대비 보정",
                     "Otsu binary": "자동 이진화", "Templates (lit)": "등록 숫자 (조명 켜짐)",
                     "Templates (unlit)": "등록 숫자 (조명 꺼짐)", "7-segment": "7세그먼트"}
            name = names.get(candidate['name'], candidate['name'])
            lines.append(f"{name}   ·   원문 {candidate['text']!r}   ·   판독값 {shown}   ·   점수 {candidate['confidence']:.0%}")
        if debug.get("engine") == "DYNO-200" and debug.get("value") is not None:
            lines.append(f"DYNO-200   {debug['value']:.2f} kgf")
        elif debug.get("stable_value") is not None:
            lines.append(
                f"안정값 {debug['stable_value']:g} kgf "
                f"(최근 5회 중 {debug['stable_count']}회)"
            )
        self.result_label.setText("\n".join(lines))


class MainWindow(QMainWindow):
    """Main window for the staged GripForceAnalyzer application."""

    request_ocr = Signal(object, object, int, int, int, str, bool)
    reset_ocr_history = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("GripForceAnalyzer")
        self.resize(1120, 860)
        self.setMinimumSize(900, 620)
        self.camera_thread: CameraThread | None = None
        self.settings_dialog = None
        self.lcd_threshold = 0
        self.scan_thread: CameraScanThread | None = None
        self.ocr_thread: QThread | None = None
        self.ocr_worker: OcrWorker | None = None
        self.ocr_roi = None
        self.ocr_ready = False
        self.ocr_busy = False
        self.ocr_due = False
        self.writer = None
        self.pending_sample = None
        self.roi_generation = 0
        self.latest_ocr_result = None
        self.latest_ocr_debug = None
        self.ocr_debug_dialog = None
        self.ocr_timer = QTimer(self)
        self.ocr_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.ocr_timer.timeout.connect(self._request_ocr)
        self.last_ocr_frame = 0
        self.ocr_completions = deque()
        self.rate_started = perf_counter()
        self.rate_timer = QTimer(self)
        self.rate_timer.setInterval(250)
        self.rate_timer.timeout.connect(self._show_ocr_rate)

        tabs = QTabWidget()
        collection = QScrollArea()
        collection.setWidgetResizable(True)
        collection.setFrameShape(QScrollArea.Shape.NoFrame)
        collection.setWidget(self._build_collection_page())
        tabs.addTab(collection, "실시간 측정")
        self.templates = TemplatePage()
        tabs.addTab(self.templates, "숫자 등록")
        self.review = ReviewPage()
        tabs.addTab(self.review, "측정 기록 검토")
        self.changes = ChangesPage()
        tabs.addTab(self.changes, "변화량 분석")
        self.fsr.received.connect(self._sensor_received)
        self.fsr.interrupted.connect(self._end_comparison)
        self.setCentralWidget(tabs)

        self.refresh_cameras()

        status = QStatusBar()
        self.camera_rate = QLabel("카메라 — FPS")
        self.camera_rate.setToolTip("최근 5초 동안 초당 수신한 영상 수 (중복 포함)")
        status.addPermanentWidget(self.camera_rate)
        self.camera_rate_timer = QTimer(self)
        self.camera_rate_timer.timeout.connect(self._show_camera_rate)
        self.ocr_rate = QLabel("초당 인식 —   ·   유효 —")
        self.ocr_rate.setToolTip(
            "최근 5초 동안 초당 인식 시도 수와 유효 판독 수"
        )
        status.addPermanentWidget(self.ocr_rate)
        status.showMessage("측정 준비 완료")
        self.setStatusBar(status)

    def _build_collection_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        heading = QLabel("악력 측정")
        heading.setStyleSheet("font-size: 22px; font-weight: 600;")
        subtitle = QLabel(
            "카메라를 연결하면 자동으로 인식을 시작합니다. 측정 자료를 남기려면 아래에서 기록 시작을 누르세요."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #64748b;")
        layout.addWidget(heading)
        layout.addWidget(subtitle)

        device_row = QHBoxLayout()
        device_row.addWidget(self._camera_panel(), 1)
        self.fsr = FsrPanel()
        device_row.addWidget(self.fsr, 1)
        layout.addLayout(device_row, 3)

        graph = QGroupBox("악력 변화   ·   최근 10초 (kgf)")
        graph_layout = QVBoxLayout(graph)
        self.plot = LivePlot()
        bridge = QCheckBox("0.25초 이하 빈 구간 연결 (주황색 점선)")
        bridge.setToolTip("양쪽에 측정값이 있을 때만 점선으로 연결합니다. 보간값은 저장하지 않습니다.")
        bridge.toggled.connect(self.plot.set_bridge)
        graph_controls = QHBoxLayout()
        graph_controls.addWidget(bridge)
        graph_controls.addStretch()
        self.compare = QPushButton("센서 비교 시작")
        self.compare.clicked.connect(self._toggle_comparison)
        graph_controls.addWidget(self.compare)
        self.details_button = QPushButton("그래프 확대")
        self.details_button.setEnabled(False)
        self.details_button.clicked.connect(self.show_graph)
        self.plot.details_requested.connect(self.show_graph)
        graph_controls.addWidget(self.details_button)
        graph_layout.addLayout(graph_controls)
        graph_layout.addWidget(self.plot)
        layout.addWidget(graph, 2)

        controls = QGroupBox("측정 기록   ·   OCR 전체 기록 + 원본 사진 및 LCD 사진")
        record_layout = QVBoxLayout(controls)
        control_layout = QHBoxLayout()
        record_layout.addLayout(control_layout)
        self.start_button = QPushButton("기록 시작")
        self.start_button.setStyleSheet("QPushButton:enabled {background:#087568;color:white;border-radius:4px;padding:5px 16px;font-weight:600;}")
        self.pause_button = QPushButton("일시정지")
        self.stop_button = QPushButton("종료 및 저장")
        self.start_button.clicked.connect(self._start_capture)
        self.pause_button.clicked.connect(self._pause_capture)
        self.stop_button.clicked.connect(self._stop_capture)
        for button in (self.start_button, self.pause_button, self.stop_button):
            button.setEnabled(False)
        control_layout.addWidget(self.start_button)
        control_layout.addWidget(self.pause_button)
        control_layout.addWidget(self.stop_button)
        self.save_rate = QComboBox()
        for rate in (5, 10, 2, 1):
            self.save_rate.addItem(f"초당 {rate}장", rate)
        self.save_rate.setToolTip("사진을 저장할 최대 빈도입니다. 숫자 인식 주기와 별개입니다.")
        self.video_check = QCheckBox("영상도 저장")
        self.collect_misses = QCheckBox("미인식 사진 추가 수집")
        self.collect_misses.setChecked(True)
        self.collect_misses.setToolTip("LCD를 찾았지만 숫자를 읽지 못한 사진을 초당 최대 1장 더 저장합니다. 영상에는 추가하지 않습니다.")
        self.video_check.setToolTip("저장한 사진으로 미리보기 영상(AVI)을 만듭니다. 실제 시간은 CSV에서 확인하세요.")
        control_layout.addSpacing(12)
        control_layout.addWidget(QLabel("사진 저장 속도"))
        control_layout.addWidget(self.save_rate)
        control_layout.addWidget(self.collect_misses)
        control_layout.addWidget(self.video_check)
        control_layout.addStretch(1)
        self.elapsed_label = QLabel("경과 0.0초")
        self.count_label = QLabel("기록 대기 중   ·   사진 저장이 밀려도 OCR 결과는 CSV에 계속 기록합니다.")
        control_layout.addWidget(self.elapsed_label)
        record_layout.addWidget(self.count_label)
        self.save_timer = QTimer(self)
        self.save_timer.timeout.connect(self._saved)
        layout.addWidget(controls)
        return page

    def _sensor_received(self, sample):
        self.changes.add_sample(sample)
        if self.changes.active:
            self.compare.setText(f"비교 종료 ({len(self.changes.samples)})")

    def _toggle_comparison(self):
        if self.changes.active:
            self._end_comparison()
            return
        sample = self.fsr.latest
        if not self.ocr_timer.isActive() or not sample or perf_counter()-sample.received > 3:
            QMessageBox.information(self, "센서 비교", "카메라와 Arduino를 연결하고 센서 데이터가 수신될 때까지 기다려 주세요.")
            return
        count = min(len(sample.channels), 3 if self.fsr.a2.isChecked() else 2)
        if self.changes.start(count):
            self.fsr.a2.setEnabled(False)
            self.compare.setText("비교 종료 (0)")

    def _end_comparison(self):
        if self.changes.active:
            self.changes.stop()
            self.compare.setText("센서 비교 시작")
            self.fsr.a2.setEnabled(True)
            self.centralWidget().setCurrentWidget(self.changes)

    def show_graph(self):
        if self.plot.points:
            GraphDetail(self, list(self.plot.points), self.plot.interval, live=self.plot,
                        title="최근 60초 기록").show()

    def _start_capture(self):
        if self.writer is not None:
            return
        base = QFileDialog.getExistingDirectory(self, "측정 기록을 저장할 폴더 선택")
        if not base or self.camera_thread is None or not self.ocr_timer.isActive():
            return
        folder = Path(base) / datetime.now().strftime("DYNO_%Y%m%d_%H%M%S_%f")
        self.writer = SampleWriter(folder, self.save_rate.currentData(), self.video_check.isChecked(),
                                   self.collect_misses.isChecked())
        self.collect_misses.setEnabled(False)
        self.save_rate.setEnabled(False)
        self.video_check.setEnabled(False)
        self.writer.finished.connect(self._capture_finished)
        self.capture_started = perf_counter()
        self.paused_at = None
        self.pause_button.setText("일시정지")
        self.start_button.setEnabled(False)
        self.pause_button.setEnabled(True)
        self.stop_button.setEnabled(True)
        self.count_label.setText("저장 준비 중")
        self.elapsed_label.setText("경과 0.0초")
        self.statusBar().showMessage(f"기록 중 · {folder.name}")
        self.writer.start()
        self.save_timer.start(250)

    def _saved(self):
        w = self.writer
        if w is None:
            return
        self.count_label.setText(
            f"OCR 기록 {w.logged}건   ·   사진 {w.count}장   ·   검토 후보 {w.candidates}장 (미인식 {w.misses}장)"
            f"   ·   저장 대기 {w.queued-w.count}/{w.image_limit}   ·   저장 지연으로 생략한 사진 {w.skipped}장"
        )
        self.elapsed_label.setText(f"경과 {(self.paused_at or perf_counter())-self.capture_started:.1f}초")

    def _pause_capture(self):
        if self.paused_at is None:
            self.paused_at = perf_counter()
            self.pause_button.setText("계속 기록")
            self.statusBar().showMessage("기록 일시정지")
        else:
            self.capture_started += perf_counter() - self.paused_at
            self.paused_at = None
            self.pause_button.setText("일시정지")
            self.statusBar().showMessage(f"기록 중 · {self.writer.folder.name}")

    def _stop_capture(self):
        if self.writer is not None:
            self.writer.stopping.set()
            self.pause_button.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.statusBar().showMessage("남은 사진을 저장하고 있습니다…")

    def _capture_finished(self):
        writer = self.writer
        self.save_timer.stop()
        if hasattr(self, "capture_started"):
            self._saved()
        self.save_rate.setEnabled(True)
        self.collect_misses.setEnabled(True)
        self.video_check.setEnabled(True)
        self.writer = None
        self.start_button.setEnabled(self.ocr_timer.isActive())
        self.pause_button.setEnabled(False)
        self.pause_button.setText("일시정지")
        self.stop_button.setEnabled(False)
        self.statusBar().showMessage(f"기록 종료 · 사진 {writer.count}장 · 지연 생략 {writer.skipped}장")
        if writer.error:
            QMessageBox.warning(self, "측정 기록", writer.error)
        if writer.count:
            self.review.open_session(writer.folder)
            self.centralWidget().setCurrentWidget(self.review)
        writer.deleteLater()

    def _camera_panel(self) -> QGroupBox:
        box = QGroupBox("악력기 카메라 및 숫자 인식")
        layout = QGridLayout(box)
        layout.addWidget(QLabel("카메라"), 0, 0)
        self.camera_selector = QComboBox()
        self.camera_selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.camera_selector.setMinimumContentsLength(9)
        layout.addWidget(self.camera_selector, 0, 1)
        self.refresh_button = QPushButton("새로고침")
        self.refresh_button.clicked.connect(self.refresh_cameras)
        layout.addWidget(self.refresh_button, 0, 2)
        self.connect_camera_button = QPushButton("연결")
        self.connect_camera_button.clicked.connect(self.connect_camera)
        layout.addWidget(self.connect_camera_button, 0, 3)
        self.disconnect_camera_button = QPushButton("연결 해제")
        self.disconnect_camera_button.setEnabled(False)
        self.disconnect_camera_button.clicked.connect(self.disconnect_camera)
        layout.addWidget(self.disconnect_camera_button, 0, 4)

        self.camera_preview = VideoPreview()
        self.camera_preview.roi_selected.connect(self._roi_selected)
        layout.addWidget(self.camera_preview, 1, 0, 1, 5)
        self.camera_status = QLabel("검색 중…")
        self.camera_status.setStyleSheet("color: #b45309;")
        layout.addWidget(QLabel("연결 상태"), 2, 0)
        layout.addWidget(self.camera_status, 2, 1, 1, 2)
        self.mirror = QCheckBox("좌우 반전")
        self.mirror.setToolTip("미리보기 화면만 좌우로 반전합니다.")
        self.mirror.setChecked(QSettings().value("preview/mirror", True, type=bool))
        self.camera_preview.mirrored = self.mirror.isChecked()
        self.mirror.toggled.connect(self.camera_preview.set_mirrored)
        layout.addWidget(self.mirror, 2, 3)
        self.settings_button = QPushButton("카메라 설정")
        self.settings_button.setEnabled(False)
        self.settings_button.clicked.connect(self._show_settings)
        layout.addWidget(self.settings_button, 2, 4)

        self.ocr_value = QLabel("— kgf")
        self.ocr_value.setStyleSheet("font-size: 24px; font-weight: 600;")
        layout.addWidget(QLabel("현재 악력"), 3, 0)
        layout.addWidget(self.ocr_value, 3, 1)
        self.ocr_confidence = QLabel("인식 신뢰도 — ")
        layout.addWidget(self.ocr_confidence, 3, 2, 1, 3)
        self.ocr_status = QLabel("카메라 연결 대기 중")
        layout.addWidget(QLabel("인식 상태"), 4, 0)
        layout.addWidget(self.ocr_status, 4, 1, 1, 4)
        self.roi_button = QPushButton("직접 지정 (EasyOCR)")
        self.roi_button.setToolTip("화면에서 숫자 부분을 드래그해 EasyOCR로 인식합니다.")
        self.roi_button.setEnabled(False)
        self.roi_button.clicked.connect(self.camera_preview.begin_roi_selection)
        layout.addWidget(self.roi_button, 5, 0, 1, 2)
        self.reset_roi_button = QPushButton("자동 인식")
        self.reset_roi_button.setEnabled(False)
        self.reset_roi_button.clicked.connect(self.reset_roi)
        layout.addWidget(self.reset_roi_button, 5, 2)
        layout.addWidget(QLabel("인식 주기"), 5, 3)
        self.ocr_interval = QComboBox()
        for ms in (33, 50, 100, 200, 500, 1000, 2000):
            self.ocr_interval.addItem(f"{ms/1000:g}초", ms)
        self.ocr_interval.setCurrentIndex(0)
        self.ocr_interval.currentIndexChanged.connect(self._update_ocr_interval)
        layout.addWidget(self.ocr_interval, 5, 4)
        layout.addWidget(QLabel("확대 배율"), 6, 0)
        self.ocr_scale = QComboBox()
        for scale in (2, 3, 4):
            self.ocr_scale.addItem(f"{scale}배", scale)
        self.ocr_scale.setCurrentIndex(1)
        layout.addWidget(self.ocr_scale, 6, 1)
        self.ocr_debug_button = QPushButton("인식 과정 보기")
        self.ocr_debug_button.setEnabled(False)
        self.ocr_debug_button.clicked.connect(self.show_ocr_debug)
        layout.addWidget(self.ocr_debug_button, 6, 2, 1, 3)
        layout.addWidget(QLabel("인식 방식"), 7, 0)
        self.auto_engine = QComboBox()
        self.auto_engine.addItem("DYNO-200 · 숫자 전용 CNN", "DYNO-200")
        self.auto_engine.addItem("Tesseract SSD Plus · 소수점", "SSD Plus")
        self.auto_engine.addItem("OpenCV · 7세그먼트", "OpenCV")
        self.auto_engine.currentIndexChanged.connect(self.reset_roi)
        layout.addWidget(self.auto_engine, 7, 1, 1, 4)
        return box

    def refresh_cameras(self) -> None:
        if self.scan_thread is not None and self.scan_thread.isRunning():
            return
        self.camera_status.setText("검색 중…")
        self.refresh_button.setEnabled(False)
        self.connect_camera_button.setEnabled(False)
        self.scan_thread = CameraScanThread(self)
        self.scan_thread.devices_found.connect(self._show_cameras)
        self.scan_thread.finished.connect(self._scan_finished)
        self.scan_thread.start()

    def _show_cameras(self, devices: list) -> None:
        self.camera_selector.clear()
        for device, name in devices:
            self.camera_selector.addItem(name, device)
            self.camera_selector.setItemData(
                self.camera_selector.count() - 1, name, Qt.ItemDataRole.ToolTipRole
            )
        if devices:
            self.camera_status.setText(f"카메라 {len(devices)}대 감지")
        else:
            self.camera_selector.addItem("사용 가능한 카메라 없음")
            self.camera_status.setText("카메라를 찾지 못했습니다")

    def _scan_finished(self) -> None:
        self.refresh_button.setEnabled(True)
        self.connect_camera_button.setEnabled(self.camera_selector.currentData() is not None)

    def connect_camera(self) -> None:
        device = self.camera_selector.currentData()
        if device is None or self.camera_thread is not None:
            return
        device_index, backend = device
        self.camera_status.setText(f"카메라 {device_index} 연결 중…")
        self.camera_selector.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.connect_camera_button.setEnabled(False)
        self.camera_thread = CameraThread(device_index, backend)
        self.camera_thread.frame_ready.connect(self._show_frame)
        self.camera_thread.connected.connect(self._camera_connected)
        self.camera_thread.failed.connect(self._camera_failed)
        self.camera_thread.finished.connect(self._camera_finished)
        self.camera_thread.start()

    def _show_frame(self, image: QImage) -> None:
        if self.ocr_roi is not None and image.size() != self.camera_preview._image.size():
            self.reset_roi()
        self.camera_preview.set_frame(image)

    def _show_settings(self):
        if self.settings_dialog is None:
            self.settings_dialog = CameraSettings(
                self.camera_thread, self.camera_selector.currentText(), self)
            self.settings_dialog.threshold_changed.connect(self._threshold_changed)
        images = (self.latest_ocr_debug or {}).get("images", {})
        self.settings_dialog.show_crop(images.get("ROI original"))
        self.settings_dialog.show()
        self.settings_dialog.raise_()

    def _threshold_changed(self, value):
        self.lcd_threshold = value
        if self.ocr_roi is None:
            self.reset_roi()

    def _show_camera_rate(self):
        fps = self.camera_thread.received_fps() if self.camera_thread else None
        self.camera_rate.setText("카메라 — FPS" if fps is None else f"카메라 {fps:.1f} FPS")

    def _camera_connected(self) -> None:
        self.camera_rate_timer.start(500)
        self.settings_button.setEnabled(True)
        self.camera_status.setText("연결됨")
        self.camera_status.setStyleSheet("color: #15803d;")
        self.disconnect_camera_button.setEnabled(True)
        self.refresh_button.setEnabled(False)
        self.roi_button.setEnabled(True)
        self.reset_roi()

    def _camera_failed(self, message: str) -> None:
        self.camera_status.setText("연결 오류")
        self.camera_status.setStyleSheet("color: #b91c1c;")
        QMessageBox.warning(self, "카메라 오류", message)

    def _camera_finished(self) -> None:
        self._end_comparison()
        self.camera_rate_timer.stop()
        self.camera_rate.setText("카메라 — FPS")
        self._stop_capture()
        self.start_button.setEnabled(False)
        self.settings_button.setEnabled(False)
        self.camera_selector.setEnabled(True)
        if self.settings_dialog is not None:
            self.settings_dialog.close()
            self.settings_dialog.deleteLater()
            self.settings_dialog = None
        self.lcd_threshold = 0
        self.ocr_timer.stop()
        self.camera_thread = None
        self.disconnect_camera_button.setEnabled(False)
        self.refresh_button.setEnabled(True)
        self.connect_camera_button.setEnabled(self.camera_selector.currentData() is not None)
        if self.camera_status.text() in ("연결됨", "연결 해제 중…"):
            self.camera_status.setText("연결 안 됨")
            self.camera_status.setStyleSheet("color: #b45309;")
            self.camera_preview.set_frame(QImage())
        self.roi_button.setEnabled(False)
        self.reset_roi()

    def disconnect_camera(self) -> None:
        if self.camera_thread is not None and self.camera_thread.isRunning():
            self.camera_status.setText("연결 해제 중…")
            self.camera_thread.requestInterruption()
            self.camera_thread.wait()

    def _roi_selected(self, roi) -> None:
        self._set_mode(roi)

    def reset_roi(self) -> None:
        self._set_mode(None)

    def _set_mode(self, roi) -> None:
        self.ocr_due = False
        self.plot.points.clear()
        self.details_button.setEnabled(False)
        self.plot.update()
        self.last_ocr_frame = 0
        self.rate_timer.stop()
        self._reset_ocr_rate()
        self.roi_generation += 1
        if self.ocr_worker is not None:
            self.reset_ocr_history.emit()
        self.ocr_timer.stop()
        self.ocr_roi = roi
        self.camera_preview.set_roi(roi)
        self.ocr_value.setText("— kgf")
        self.ocr_confidence.setText("인식 신뢰도 — ")
        self.latest_ocr_result = None
        self.latest_ocr_debug = None
        self.templates.update_live(None)
        self.ocr_debug_button.setEnabled(False)
        if self.settings_dialog is not None:
            self.settings_dialog.show_crop(None)
        self.reset_roi_button.setEnabled(self.camera_thread is not None)
        if self.ocr_debug_dialog is not None:
            self.ocr_debug_dialog.set_debug({})
        if self.camera_thread is None:
            self.ocr_status.setText("카메라 연결 대기 중")
        elif self.ocr_ready:
            self._begin_ocr_polling()
        else:
            self._start_ocr_worker()

    def _start_ocr_worker(self) -> None:
        if self.ocr_thread is not None:
            return
        self.ocr_thread = QThread(self)
        self.ocr_worker = OcrWorker()
        self.ocr_worker.moveToThread(self.ocr_thread)
        self.ocr_thread.finished.connect(self.ocr_worker.close)
        self.ocr_thread.finished.connect(self.ocr_worker.deleteLater)
        self.ocr_thread.started.connect(self.ocr_worker.initialize)
        self.request_ocr.connect(self.ocr_worker.recognize)
        self.reset_ocr_history.connect(self.ocr_worker.reset_history)
        self.templates.changed.connect(self.ocr_worker.reload_templates)
        self.ocr_worker.ready.connect(self._ocr_initialized)
        self.ocr_worker.failed.connect(self._ocr_failed)
        self.ocr_worker.result_ready.connect(self._ocr_result_received)
        self.ocr_thread.start()

    @Slot()
    def _ocr_initialized(self) -> None:
        self.ocr_ready = True
        if self.camera_thread is not None:
            self._begin_ocr_polling()

    def _ocr_failed(self, message: str) -> None:
        self.ocr_status.setText("숫자 인식 불가")
        self.ocr_value.setText("— kgf")
        self.ocr_confidence.setText("인식 신뢰도 — ")
        QMessageBox.warning(self, "숫자 인식 오류", message)

    def _begin_ocr_polling(self) -> None:
        self.start_button.setEnabled(self.writer is None)
        self._reset_ocr_rate()
        self.rate_timer.start()
        self.ocr_timer.setInterval(int(self.ocr_interval.currentData()))
        self.ocr_status.setText("자동 인식 · LCD 찾는 중" if self.ocr_roi is None
                                else "직접 지정 · EasyOCR 준비 중…")
        self.ocr_timer.start()

    def _update_ocr_interval(self) -> None:
        self.ocr_due = False
        self.plot.interval = self.ocr_interval.currentData() / 1000
        if self.ocr_timer.isActive():
            self._reset_ocr_rate()
            self.ocr_timer.setInterval(int(self.ocr_interval.currentData()))

    def _reset_ocr_rate(self):
        self.rate_started = perf_counter()
        self.ocr_completions.clear()
        self.ocr_rate.setText("초당 인식 —   ·   유효 —")

    def _show_ocr_rate(self):
        now = perf_counter()
        elapsed = min(5.0, now - self.rate_started)
        if elapsed < 1:
            return
        while self.ocr_completions and self.ocr_completions[0][0] <= now - 5:
            self.ocr_completions.popleft()
        processed = len(self.ocr_completions)
        valid = sum(ok for _, ok in self.ocr_completions)
        self.ocr_rate.setText(
            f"초당 인식 {processed / elapsed:.1f}회   ·   유효 {valid / elapsed:.1f}회"
        )

    @Slot()
    def _request_ocr(self) -> None:
        if self.camera_thread is None or not self.ocr_ready or not self.ocr_timer.isActive():
            return
        if self.ocr_busy:
            self.ocr_due = True
            return
        self.ocr_due = False
        self.last_ocr_frame, frame, received, utc = self.camera_thread.frame_after(self.last_ocr_frame)
        if frame is None:
            if not self.last_ocr_frame:
                self.ocr_status.setText("카메라 영상 대기 중")
            return
        self.ocr_busy = True
        recording = self.writer if self.writer and self.paused_at is None else None
        self.pending_sample = (recording, frame, {
            "frame": self.last_ocr_frame, "timestamp": utc, "received_monotonic": received,
            "engine": self.auto_engine.currentData() if self.ocr_roi is None else "EasyOCR",
            "roi": self.ocr_roi, "scale": self.ocr_scale.currentData(),
            "threshold": self.lcd_threshold, "interval_ms": self.ocr_interval.currentData(),
        })
        self.request_ocr.emit(
            frame, self.ocr_roi, int(self.ocr_scale.currentData()), self.roi_generation,
            self.lcd_threshold, self.auto_engine.currentData(),
            self.templates.isVisible() or self.ocr_debug_dialog is not None
        )

    def show_ocr_debug(self) -> None:
        if self.latest_ocr_debug is None:
            return
        if self.ocr_debug_dialog is None:
            self.ocr_debug_dialog = OcrDebugDialog(self)
            self.ocr_debug_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.ocr_debug_dialog.destroyed.connect(
                lambda: setattr(self, "ocr_debug_dialog", None)
            )
        self.ocr_debug_dialog.set_debug(self.latest_ocr_debug)
        self.ocr_debug_dialog.show()
        self.ocr_debug_dialog.raise_()

    @Slot(object, float, float, str, str, int, object)
    def _ocr_result_received(self, value, confidence: float, monotonic_time: float,
                             timestamp: str, message: str, generation: int,
                             debug: object) -> None:
        self.ocr_busy = False
        recording, frame, row = self.pending_sample
        self.pending_sample = None
        if (recording is not None and recording is self.writer) or self.changes.includes(row["received_monotonic"]):
            row.update(ocr_timestamp=timestamp, ocr_monotonic=monotonic_time,
                       value=value, confidence=confidence, valid=value is not None,
                       status=message, detected_box=debug.get("box"), light=debug.get("light", ""),
                       candidates=json.dumps(debug.get("candidates", []), default=float))
            self.changes.add_frame(row.copy())
            if recording is not None and recording is self.writer:
                recording.submit(frame, debug.get("images", {}).get("ROI original"), row)
        if generation != self.roi_generation or self.camera_thread is None:
            return
        self.plot.add(row["received_monotonic"], value)
        self.details_button.setEnabled(True)
        if self.ocr_roi is None:
            self.camera_preview.show_detection(debug.get("outline"))
        if message.startswith("OCR error:"):
            self._end_comparison()
            self._stop_capture()
            self.start_button.setEnabled(False)
            self.ocr_timer.stop()
            self.rate_timer.stop()
            self._reset_ocr_rate()
            self.ocr_status.setToolTip(message)
            message = "인식 오류 · 마우스를 올려 원인을 확인하세요"
        self.latest_ocr_debug = debug
        self.templates.update_live(debug)
        if self.settings_dialog is not None and self.settings_dialog.isVisible():
            self.settings_dialog.show_crop(debug.get("images", {}).get("ROI original"))
        self.ocr_debug_button.setEnabled(bool(debug.get("images")))
        if self.ocr_debug_dialog is not None:
            self.ocr_debug_dialog.set_debug(debug)
        is_valid = value is not None
        if debug.get("candidates") and monotonic_time >= self.rate_started:
            self.ocr_completions.append((monotonic_time, is_valid))
        self.latest_ocr_result = {
            "value": value,
            "confidence": confidence,
            "monotonic_time": monotonic_time,
            "timestamp": timestamp,
            "valid": is_valid,
        }
        engine = self.auto_engine.currentData() if self.ocr_roi is None else "EasyOCR"
        if is_valid and engine == "DYNO-200":
            self.ocr_value.setText(f"{value:.2f} kgf")
        elif is_valid and engine == "SSD Plus":
            self.ocr_value.setText(f"{value:.2f}".removesuffix("0") + " kgf")
        else:
            self.ocr_value.setText(f"{value:g} kgf" if is_valid else "— kgf")
        label = "숫자 점수" if engine in ("OpenCV", "DYNO-200") else "인식 신뢰도"
        self.ocr_confidence.setText(f"{label}: {confidence:.0%}" if confidence > 0 else f"{label}: —")
        self.ocr_status.setText(message)
        if self.ocr_due and self.ocr_timer.isActive():
            # Coalesce missed ticks into one request for the newest frame.
            self.ocr_timer.start()
            self._request_ocr()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.changes.active or not self.changes.saved:
            if QMessageBox.question(self, "저장하지 않은 비교 기록",
                                    "비교 기록을 저장하지 않고 종료할까요?") != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.fsr.shutdown()
        if self.writer is not None:
            self._stop_capture()
            self.writer.wait()
            if self.writer.error:
                QMessageBox.warning(self, "측정 기록", self.writer.error)
        if self.settings_dialog is not None:
            self.settings_dialog.close()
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
