"""Small OpenCV camera worker used by the main window."""

import time
from threading import Lock

import cv2
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage


class CameraScanThread(QThread):
    devices_found = Signal(list)

    def run(self) -> None:
        devices = []
        for index in range(10):
            if self.isInterruptionRequested():
                break
            capture = cv2.VideoCapture(index, cv2.CAP_ANY)
            if capture.isOpened():
                devices.append((index, f"Camera {index}"))
            capture.release()
        self.devices_found.emit(devices)


class CameraThread(QThread):
    frame_ready = Signal(QImage)
    connected = Signal()
    failed = Signal(str)

    def __init__(self, device_index: int) -> None:
        super().__init__()
        self.device_index = device_index
        self._frame_lock = Lock()
        self._latest_frame = None

    def latest_frame(self):
        with self._frame_lock:
            return None if self._latest_frame is None else self._latest_frame.copy()

    def run(self) -> None:
        capture = cv2.VideoCapture(self.device_index, cv2.CAP_ANY)
        try:
            if not capture.isOpened():
                self.failed.emit(f"Could not open camera {self.device_index}.")
                return

            self.connected.emit()
            while not self.isInterruptionRequested():
                ok, frame = capture.read()
                if not ok:
                    self.failed.emit("The camera stopped providing video frames.")
                    break
                with self._frame_lock:
                    self._latest_frame = frame
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width, channels = rgb.shape
                image = QImage(
                    rgb.data, width, height, channels * width, QImage.Format.Format_RGB888
                ).copy()
                self.frame_ready.emit(image)
                time.sleep(0.01)
        finally:
            capture.release()
