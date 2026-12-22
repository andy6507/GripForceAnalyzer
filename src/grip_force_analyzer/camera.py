"""Small OpenCV camera worker used by the main window."""

import time
from collections import deque
from datetime import datetime, timezone
from queue import Empty, SimpleQueue
from threading import Lock

import cv2
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage


class CameraScanThread(QThread):
    devices_found = Signal(list)

    def run(self) -> None:
        enumerate_devices = getattr(cv2.videoio_registry, "enumerateDevices", None)
        if enumerate_devices is not None:
            # Device indices are local to a backend. Keep the same one on open.
            for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_FFMPEG):
                if self.isInterruptionRequested():
                    return
                try:
                    devices = enumerate_devices(backend)
                except cv2.error:
                    continue
                if devices:
                    self.devices_found.emit([
                        ((d.cam_idx, backend), f"카메라 {d.cam_idx} · {d.cam_name}")
                        for d in devices
                    ])
                    return

        # Older OpenCV builds lack enumeration. Qt provides the device count,
        # but the order of its friendly names may differ from OpenCV's.
        from PySide6.QtMultimedia import QMediaDevices

        self.devices_found.emit([
            ((index, cv2.CAP_ANY), f"카메라 {index}")
            for index in range(len(QMediaDevices.videoInputs()))
        ])


PROPERTIES = {
    "Width": cv2.CAP_PROP_FRAME_WIDTH,
    "Height": cv2.CAP_PROP_FRAME_HEIGHT,
    "Auto focus": cv2.CAP_PROP_AUTOFOCUS,
    "Focus": cv2.CAP_PROP_FOCUS,
    "Auto exposure": cv2.CAP_PROP_AUTO_EXPOSURE,
    "Exposure": cv2.CAP_PROP_EXPOSURE,
    "Brightness": cv2.CAP_PROP_BRIGHTNESS,
    "Contrast": cv2.CAP_PROP_CONTRAST,
}


class CameraThread(QThread):
    settings_ready = Signal(dict, list)
    frame_ready = Signal(QImage)
    connected = Signal()
    failed = Signal(str)

    def __init__(self, device_index: int, backend: int = cv2.CAP_ANY) -> None:
        super().__init__()
        self.device_index = device_index
        self.backend = backend
        self._frame_lock = Lock()
        self._latest_frame = None
        self._frame_number = 0
        self._frame_times = deque()
        self.settings_requests = SimpleQueue()

    def received_fps(self):
        """Camera read completions over the last five seconds, including duplicates."""
        with self._frame_lock:
            now = time.perf_counter()
            while self._frame_times and self._frame_times[0] <= now - 5:
                self._frame_times.popleft()
            if not self._frame_times:
                return 0.0 if self._frame_number else None
            elapsed = now - self._first_frame_at
            if elapsed < 1:
                return None
            if elapsed < 5:
                return (len(self._frame_times) - 1) / elapsed
            return len(self._frame_times) / 5

    def _process_settings(self, capture):
        try:
            changes = self.settings_requests.get_nowait()
        except Empty:
            return
        rejected = []
        values = {}
        for name, prop in PROPERTIES.items():
            if name in changes:
                try:
                    if not capture.set(prop, changes[name]):
                        rejected.append(name)
                except cv2.error:
                    rejected.append(name)
        for name, prop in PROPERTIES.items():
            try:
                values[name] = capture.get(prop)
            except cv2.error:
                values[name] = None
        self.settings_ready.emit(values, rejected)

    def frame_after(self, previous):
        with self._frame_lock:
            if self._latest_frame is None or previous == self._frame_number:
                return previous, None, None, None
            return (self._frame_number, self._latest_frame.copy(),
                    self._received_at, self._received_utc)

    def run(self) -> None:
        capture = cv2.VideoCapture()
        try:
            if not capture.open(self.device_index, self.backend):
                self.failed.emit(f"카메라 {self.device_index} 연결 실패")
                return

            while not self.isInterruptionRequested():
                self._process_settings(capture)
                ok, frame = capture.read()
                received = time.perf_counter()
                utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                if not ok or frame is None or not frame.size:
                    self.failed.emit("카메라 영상 수신이 중단됐습니다."
                                     if self._frame_number else "카메라에서 영상을 받지 못했습니다.")
                    break
                with self._frame_lock:
                    self._latest_frame = frame
                    self._received_at = received
                    self._received_utc = utc
                    if not self._frame_number:
                        self._first_frame_at = received
                    self._frame_times.append(received)
                    while self._frame_times[0] <= received - 5:
                        self._frame_times.popleft()
                    self._frame_number += 1
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width, channels = rgb.shape
                image = QImage(
                    rgb.data, width, height, channels * width, QImage.Format.Format_RGB888
                ).copy()
                if self._frame_number == 1:
                    self.connected.emit()
                self.frame_ready.emit(image)
                time.sleep(0.01)
        except cv2.error as exc:
            self.failed.emit(f"카메라 {self.device_index} 오류 · {exc}")
        finally:
            capture.release()
