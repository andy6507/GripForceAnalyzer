"""DYNO-200 reference images grouped by illumination and digit."""

import logging
import re
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QStandardPaths


def template_root():
    return Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation)) / "dyno-templates"


def slot_labels(text):
    if not re.fullmatch(r"[1-9]?[0-9][.][0-9]{2}", text.strip()):
        raise ValueError("소수점 아래 두 자리까지 입력하세요. 예시 5.20 또는 16.45")
    return text.strip().replace(".", "").rjust(4)


def normalized(cell):
    return cv2.GaussianBlur(cv2.resize(cell, (32, 64), interpolation=cv2.INTER_AREA),
                            (3, 3), 0)


def register(sample, text, mode):
    digits = slot_labels(text)
    cells = sample["cells"]
    for digit, cell in zip(digits, cells):
        density = np.mean(cell > 0)
        if digit == " ":
            if density > .065:
                raise ValueError("십의 자리 숫자가 있는지 확인하세요.")
        elif not .04 < density < .78:
            raise ValueError("숫자가 흐리거나 누락됐습니다. 더 선명한 화면에서 정지하세요.")
    parent = template_root() / mode
    name = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + digits.strip()
    folder = parent / name
    pending = parent / ("." + name)
    pending.mkdir(parents=True, exist_ok=False)
    if not sample["images"]["ROI original"].save(str(pending / "lcd.png")):
        raise OSError("LCD 원본 사진을 저장할 수 없습니다.")
    for index, (digit, cell) in enumerate(zip(digits, cells)):
        if digit != " ":
            ok, png = cv2.imencode(".png", cell)
            if not ok:
                raise OSError("숫자 사진 인코딩 실패")
            (pending / f"{index}_{digit}.png").write_bytes(png.tobytes())
    pending.rename(folder)
    return folder


def load_templates():
    bank = {"lit": {}, "unlit": {}}
    for mode, groups in bank.items():
        for path in sorted((template_root()/mode).glob("[0-9]*/[0-3]_[0-9].png")):
            if (path.parent / "excluded").exists():
                continue
            try:
                cell = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8),
                                    cv2.IMREAD_GRAYSCALE)
                if cell is not None:
                    groups.setdefault(path.stem[-1], []).append(normalized(cell))
            except (OSError, cv2.error):
                logging.warning("Cannot read template %s", path)
    return bank


def match_slots(cells, groups):
    """Compare each slot with independent digit classes, allowing small shifts."""
    if not groups:
        return "", 0.
    digits, scores = "", []
    for index, cell in enumerate(cells):
        if index == 0 and np.mean(cell > 0) < .035:
            continue
        padded = cv2.copyMakeBorder(normalized(cell), 4, 4, 3, 3, cv2.BORDER_CONSTANT)
        matches = []
        for digit, refs in groups.items():
            score = max(float(cv2.matchTemplate(padded, ref, cv2.TM_CCOEFF_NORMED).max())
                        for ref in refs[-12:])
            matches.append((score, digit))
        matches.sort(reverse=True)
        score, digit = matches[0]
        margin = score - matches[1][0] if len(matches) > 1 else 0
        reliable = score >= .78 and margin >= .045 and not (index == 0 and digit == "0")
        digits += digit if reliable else "?"
        scores.append(max(0., score))
    return digits, min(scores)
