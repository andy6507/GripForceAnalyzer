"""LCD digit recognition isolated from the user interface."""

import re
import time
from datetime import datetime, timezone

import cv2
from PySide6.QtCore import QObject, Signal, Slot


class OcrWorker(QObject):
    ready = Signal()
    failed = Signal(str)
    result_ready = Signal(object, float, float, str, str, int)

    def __init__(self) -> None:
        super().__init__()
        self.reader = None

    @Slot()
    def initialize(self) -> None:
        try:
            import easyocr

            self.reader = easyocr.Reader(["en"], gpu=False, verbose=False)
            self.ready.emit()
        except Exception as exc:
            self.failed.emit(f"OCR initialization failed: {exc}")

    @Slot(object, object, int)
    def recognize(self, frame, roi, generation: int) -> None:
        try:
            x, y, width, height = roi
            if self.reader is None or width < 8 or height < 8:
                raise ValueError("OCR is not ready or the selected ROI is too small.")
            crop = frame[y : y + height, x : x + width]
            if crop.size == 0:
                raise ValueError("The selected LCD area is outside the camera image.")

            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            enlarged = cv2.resize(gray, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
            contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(enlarged)
            results = self.reader.readtext(
                contrast,
                detail=1,
                paragraph=False,
                allowlist="0123456789.",
                decoder="greedy",
            )
            pieces = sorted(results, key=lambda item: min(point[0] for point in item[0]))
            text = "".join(item[1].replace(" ", "") for item in pieces)
            confidence = (
                sum(float(item[2]) for item in pieces) / len(pieces) if pieces else 0.0
            )
            match = re.fullmatch(r"\d{1,4}(?:\.\d{1,2})?", text)
            value = float(text) if match and confidence >= 0.25 else None
            if value is not None and not 0 <= value <= 9999.99:
                value = None
            message = "Recognized" if value is not None else "Waiting for a valid reading"
            self.result_ready.emit(
                value, confidence, time.perf_counter(),
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                message, generation,
            )
        except Exception as exc:
            self.result_ready.emit(
                None, 0.0, time.perf_counter(),
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                f"OCR error: {exc}", generation,
            )
