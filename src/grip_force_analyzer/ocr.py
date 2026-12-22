"""LCD image preprocessing, EasyOCR inference, and short-window stabilization."""

import logging
import os
from pathlib import Path
import re
import time
from collections import deque
from datetime import datetime, timezone

import cv2
from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage

from grip_force_analyzer.seven_segment import (
    LcdTracker, decode_lcd, dyno_cells, dyno_digits, find_lcd, find_portrait_lcd, has_backlight, lcd_mask,
)
from grip_force_analyzer.templates import load_templates, match_slots
from grip_force_analyzer import digit_cnn

ALLOWLIST = "0123456789."
VALUE_PATTERN = re.compile(r"\d{1,4}(?:\.\d{1,2})?\Z")


def _to_qimage(image):
    if image.ndim == 2:
        height, width = image.shape
        return QImage(image.data, width, height, width, QImage.Format.Format_Grayscale8).copy()
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    height, width, channels = rgb.shape
    return QImage(
        rgb.data, width, height, channels * width, QImage.Format.Format_RGB888
    ).copy()


def _read_candidate(reader, image, name):
    results = reader.readtext(
        image,
        detail=1,
        paragraph=False,
        allowlist=ALLOWLIST,
        decoder="greedy",
    )
    pieces = sorted(results, key=lambda item: min(point[0] for point in item[0]))
    text = "".join(str(item[1]).replace(" ", "") for item in pieces)
    confidence = (
        sum(float(item[2]) for item in pieces) / len(pieces) if pieces else 0.0
    )
    value = _normalize_reading(text) if confidence >= 0.25 else None
    return {
        "name": name,
        "text": text,
        "value": value,
        "confidence": confidence,
    }


def _similar(a, b):
    return abs(a - b) <= max(0.1, 0.01 * max(abs(a), abs(b)))


def _normalize_reading(text):
    normalized = re.sub(r"\s+", "", text)
    if normalized.count(".") > 1 or normalized.startswith(".") or normalized.endswith("."):
        return None
    if VALUE_PATTERN.fullmatch(normalized) is None:
        return None
    value = float(normalized)
    return value if 0 <= value <= 9999.99 else None


def _dyno_value(text):
    # 0.00 through 99.99. Only the tens slot may be blank.
    if not re.fullmatch(r"(?:[1-9]?[0-9])\.?[0-9]{2}", text):
        return None
    return int(text.replace(".", "")) / 100


class OcrWorker(QObject):
    ready = Signal()
    failed = Signal(str)
    result_ready = Signal(object, float, float, str, str, int, object)

    def __init__(self) -> None:
        super().__init__()
        self.reader = None
        self.tess = None
        self.recent_values = deque(maxlen=5)
        self.previous_box = None
        self.tracker = LcdTracker()
        self.bank = {"lit": {}, "unlit": {}}

    @Slot()
    def reset_history(self) -> None:
        self.tracker.reset()
        self.recent_values.clear()
        self.previous_box = None

    @Slot()
    def reload_templates(self):
        self.bank = load_templates()
        self.reset_history()

    @Slot()
    def initialize(self) -> None:
        self.reload_templates()
        self.ready.emit()

    def _load_easyocr(self):
        if self.reader is not None:
            return
        try:
            import easyocr

            self.reader = easyocr.Reader(["en"], gpu=False, verbose=False)
        except Exception as exc:
            raise RuntimeError(f"EasyOCR 초기화 실패 · {exc}") from exc

    @Slot()
    def close(self):
        if self.tess is not None:
            self.tess.End()
            self.tess = None

    def _ssd_candidates(self, gray, mask, dyno=False):
        if self.tess is None:
            from tesserocr import PyTessBaseAPI, PSM, OEM

            folder = Path(__file__).resolve().parent
            # Prefer a relative path when the Windows project root contains Hangul.
            try:
                path = os.path.relpath(folder)
            except ValueError:
                path = str(folder)
            self.tess = PyTessBaseAPI(path=path, lang="ssd_plus",
                                      oem=OEM.LSTM_ONLY, psm=PSM.SINGLE_LINE)
            self.tess.SetVariable("tessedit_char_whitelist", ALLOWLIST)
        candidates = []
        for name, image in (("SSD Plus gray", gray), ("SSD Plus binary", cv2.bitwise_not(mask))):
            padded = cv2.copyMakeBorder(image, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
            height, width = padded.shape
            self.tess.SetImageBytes(padded.tobytes(), width, height, 1, width)
            text = self.tess.GetUTF8Text().strip()
            score = self.tess.MeanTextConf() / 100
            if dyno:
                value = _dyno_value(text)
            else:
                value = _normalize_reading(text) if re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,2}", text) else None
            if score < .5 or (value is not None and value > 200):
                value = None
            candidates.append(dict(name=name, text=text, confidence=score, value=value))
        return candidates

    @Slot(object, object, int, int, int, str, bool)
    def recognize(self, frame, roi, scale: int, generation: int, threshold=0,
                  engine="OpenCV", detailed=False) -> None:
        try:
            cnn = None
            tracked = False
            portrait = False
            retry = None
            if roi is None:
                outline = []
                crop, box = find_lcd(frame, self.previous_box, outline=outline)
                if engine == "DYNO-200" and digit_cnn.MODEL.exists():
                    if crop is None or crop.shape[1] < 96 or crop.shape[0] < 32:
                        crop, box = find_portrait_lcd(frame, outline=outline)
                        portrait = crop is not None
                        if crop is None:
                            fallback = self.tracker.locate(frame)
                            if fallback is not None:
                                crop, box, outline = fallback
                                tracked = True
                    if crop is not None:
                        cnn = digit_cnn.predict(crop)
                        if cnn[1] < digit_cnn.MIN_SCORE or _dyno_value(cnn[0]) is None:
                            retry = digit_cnn.retry(crop)
                            if retry:
                                cnn = retry[:2]
                        if not tracked and cnn[1] >= .90 and _dyno_value(cnn[0]) is not None:
                            self.tracker.remember(frame, outline, crop)
                        if portrait and (cnn[1] < .90 or _dyno_value(cnn[0]) is None):
                            crop, box = None, None
                        elif tracked and cnn[1] < .90:
                            cnn = ("?", 0.)
                        elif not tracked and cnn[1] < .90:
                            self.tracker.reset()
                else:
                    self.tracker.reset()
                self.previous_box = box
                if crop is None:
                    self.recent_values.clear()
                    message = "자동 인식 · LCD 찾는 중"
                    self._emit_result(None, 0, message, generation, {
                        "images": {}, "candidates": [], "message": message,
                    })
                    return
            else:
                self.tracker.reset()
                x, y, width, height = roi
                crop = frame[y : y + height, x : x + width]
            if crop.size == 0:
                raise ValueError("지정한 영역이 카메라 화면을 벗어났습니다.")

            scale = max(2, min(4, int(scale)))
            if cnn is not None and not detailed and cnn[1] >= digit_cnn.MIN_SCORE:
                value = _dyno_value(cnn[0])
                if value is not None:
                    self._finish_segments(value, cnn[1], generation, None, {
                        "box": box, "outline": outline, "scale": scale, "threshold": threshold,
                        "engine": engine, "value": value, "light": "lit" if has_backlight(crop) else "unlit",
                        "tracked": tracked, "retry": retry,
                        "images": {"ROI original": _to_qimage(crop)},
                        "candidates": [dict(name="Digit CNN", text=cnn[0], value=value,
                                            confidence=cnn[1])],
                    })
                    return
            enlarged_color = cv2.resize(
                crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
            )
            if roi is None:
                self._read_segments(crop, enlarged_color, box, scale, generation, threshold, engine, cnn, outline,
                                    tracked, retry)
                return
            self._load_easyocr()
            gray = cv2.cvtColor(enlarged_color, cv2.COLOR_BGR2GRAY)
            contrast = cv2.createCLAHE(
                clipLimit=2.0, tileGridSize=(8, 8)
            ).apply(gray)
            _, binary = cv2.threshold(
                contrast, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU
            )

            candidates = [
                _read_candidate(self.reader, enlarged_color, "Original"),
                _read_candidate(self.reader, contrast, "CLAHE contrast"),
                _read_candidate(self.reader, binary, "Otsu binary"),
            ]
            decimal_layouts = {}
            for item in candidates:
                if item["value"] is not None:
                    digits = item["text"].replace(".", "").replace(" ", "")
                    decimal_layouts.setdefault(digits, set()).add(item["text"])
            decimal_ambiguous = any(
                len(layouts) > 1 for layouts in decimal_layouts.values()
            )
            valid = [item for item in candidates if item["value"] is not None]
            best = max(valid or candidates, key=lambda item: item["confidence"])
            current_value = None if decimal_ambiguous else best["value"]
            self.recent_values.append((current_value, best["confidence"]))
            stable_value, stable_confidence, stable_count = self._stable_reading(
                current_value
            )

            if stable_value is not None:
                message = f"안정 ({stable_count}/5)"
                output_value = stable_value
                output_confidence = stable_confidence
            elif decimal_ambiguous:
                message = "소수점 위치 확인 중"
                output_value = None
                output_confidence = best["confidence"]
            elif best["value"] is not None:
                message = f"안정화 중 ({stable_count}/3)"
                output_value = None
                output_confidence = best["confidence"]
            else:
                message = "숫자 인식 대기 중"
                output_value = None
                output_confidence = best["confidence"]

            debug = {
                "images": {
                    "ROI original": _to_qimage(crop),
                    "ROI enlarged": _to_qimage(gray),
                    "CLAHE contrast": _to_qimage(contrast),
                    "Otsu binary": _to_qimage(binary),
                },
                "scale": scale,
                "candidates": candidates,
                "selected": best["name"],
                "stable_value": stable_value,
                "stable_count": stable_count,
                "message": message,
            }
            self._emit_result(
                output_value, output_confidence, message, generation, debug
            )
        except Exception as exc:
            logging.exception("LCD recognition failed")
            self.recent_values.append((None, 0.0))
            self._emit_result(
                None, 0.0, f"OCR error: {exc}", generation,
                {"images": {}, "candidates": [], "message": f"OCR error: {exc}"},
            )

    def _read_segments(self, crop, enlarged, box, scale, generation, threshold, engine, cnn, outline,
                       tracked=False, retry=None):
        gray = cv2.cvtColor(enlarged, cv2.COLOR_BGR2GRAY)
        reason = None
        cells = None
        mode = "lit" if has_backlight(enlarged) else "unlit"
        if engine == "DYNO-200":
            # The large elliptical black-hat kernel grows quadratically with
            # zoom. Extract unlit strokes at camera resolution, then scale.
            if mode == "unlit" and not threshold and crop.shape[0] >= 96:
                native = lcd_mask(crop)
                mask = cv2.resize(native, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
            else:
                mask = lcd_mask(enlarged, threshold)
            cells = dyno_cells(mask)
            digits, quality = dyno_digits(mask, cells)
            slot_value = _dyno_value(digits) if quality >= .6 else None
            cnn_digits, cnn_score = cnn or ("?", 0.)
            cnn_value = _dyno_value(cnn_digits) if cnn_score >= digit_cnn.MIN_SCORE else None
            groups = self.bank[mode]
            matched, similarity = match_slots(cells, groups) if groups else ("", 0.)
            reference = _dyno_value(matched)
            need_ssd = cnn_value is None and (slot_value is not None or reference is not None)
            candidates = self._ssd_candidates(gray, mask, dyno=True) if need_ssd else []
            valid = [item for item in candidates if item["value"] is not None]
            candidates.append(dict(name="LCD slots", text=digits, value=slot_value,
                                   confidence=quality))
            score = quality
            value = slot_value
            if slot_value is None:
                reason = "숫자 위치 불분명"
            elif any(item["value"] != slot_value for item in valid):
                value = None
                reason = "판독 결과 불일치"
            elif not valid and quality < .8:
                value = None
                reason = "숫자 획 불분명"
            if groups:
                candidates.append(dict(name=f"Templates ({mode})", text=matched,
                                       confidence=similarity, value=reference))
                # One vote per method. The two SSD inputs share a model.
                readings = {item["value"] for item in valid}
                ssd = next(iter(readings)) if len(readings) == 1 else None
                if reference is not None and reference in (slot_value, ssd):
                    value, reason = reference, None
                    score = similarity
                elif (reference is not None and len(groups) == 10
                      and value != reference and not (slot_value is not None and slot_value == ssd)):
                    value = None
                    reason = "등록 숫자와 일치 여부 확인 중"
            candidates.insert(0, dict(name="Digit CNN", text=cnn_digits,
                                      value=cnn_value, confidence=cnn_score))
            if cnn_value is not None:
                value, score, reason = cnn_value, cnn_score, None
            elif value is not None and digit_cnn.MODEL.exists():
                # Require independent corroboration on ambiguous or empty LCDs.
                if not any(c["value"] == value for c in candidates
                           if c["name"] not in ("LCD slots", "Digit CNN")):
                    value, reason = None, "숫자 획 확인 중"
        elif engine == "SSD Plus":
            mask = lcd_mask(enlarged, threshold)
            candidates = self._ssd_candidates(gray, mask)
            valid = [item for item in candidates if item["value"] is not None]
            best = max(valid or candidates, key=lambda item: item["confidence"])
            score = best["confidence"]
            value = best["value"] if len({item["value"] for item in valid}) == 1 else None
        else:
            text, score, mask = decode_lcd(enlarged, threshold)
            value = _normalize_reading(text)
            if score < .6 or (value is not None and value > 200):
                value = None
            candidates = [dict(name="7-segment", text=text, value=value, confidence=score)]
        debug = {
            "box": box, "outline": outline, "scale": scale, "threshold": threshold,
            "tracked": tracked, "retry": retry,
            "engine": engine, "value": value,
            "cells": cells, "light": mode,
            "images": {
                "ROI original": _to_qimage(crop),
                "ROI enlarged": _to_qimage(gray),
                "CLAHE contrast": _to_qimage(cv2.createCLAHE(2.0, (8, 8)).apply(gray)),
                "Otsu binary": _to_qimage(mask),
            },
            "candidates": candidates,
        }
        self._finish_segments(value, score, generation, reason, debug)

    def _finish_segments(self, value, score, generation, reason, debug):
        if debug.get("tracked") and (score < .90 or debug["candidates"][0]["value"] is None):
            value, score, reason = None, 0., "추적 영역 재확인 중"
            debug["value"] = None
        self.recent_values.append((value, score))
        stable, _, count = self._stable_reading(value)
        engine = debug["engine"]
        if reason:
            light = "조명 켜짐" if debug["light"] == "lit" else "조명 꺼짐"
            message = f"LCD 감지 ({light}) · {reason}"
        elif value is None:
            message = "SSD Plus · 소수점과 숫자 확인 중" if engine == "SSD Plus" else "LCD 감지 · 숫자 불분명"
        else:
            message = f"{engine} · " + ("안정" if stable is not None else "실시간")
        if debug.get("tracked"):
            message += " · 위치 추적"
        if debug.get("retry"):
            _, _, method, votes = debug["retry"]
            message += f" · {method} {votes}회 일치"
        debug.update(message=message, stable_value=stable, stable_count=count)
        self._emit_result(value, score, message, generation, debug)

    def _stable_reading(self, current_value):
        if current_value is None:
            return None, 0.0, 0
        readings = [entry for entry in self.recent_values if entry[0] is not None]
        if not readings:
            return None, 0.0, 0
        cluster = [entry for entry in readings if _similar(entry[0], current_value)]
        if len(cluster) < 3:
            return None, 0.0, len(cluster)
        cluster.sort(key=lambda entry: entry[0])
        middle = len(cluster) // 2
        median = (
            cluster[middle][0]
            if len(cluster) % 2
            else (cluster[middle - 1][0] + cluster[middle][0]) / 2
        )
        confidence = sum(entry[1] for entry in cluster) / len(cluster)
        return median, confidence, len(cluster)

    def _emit_result(self, value, confidence, message, generation, debug):
        self.result_ready.emit(
            value,
            float(confidence),
            time.perf_counter(),
            datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            message,
            generation,
            debug,
        )
