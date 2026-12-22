"""Keep captured samples immutable and annotations separate."""

import csv
import json
from collections import Counter, deque
from datetime import datetime
from math import isfinite
from pathlib import Path
from queue import SimpleQueue, Empty
from threading import Event

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage


class ReviewFilter:
    """Rank LCD crops for manual review without changing the raw samples."""

    def __init__(self):
        self.recent = deque(maxlen=12)

    def classify(self, crop, row):
        if crop is None or crop.isNull():
            return "no_lcd"
        image = crop.convertToFormat(QImage.Format.Format_Grayscale8)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
            image.height(), image.bytesPerLine())[:, :image.width()]
        gray = cv2.resize(pixels, (160, 64), interpolation=cv2.INTER_AREA)[4:-4, 6:-6]
        low, high = np.percentile(gray, (3, 97))
        if high - low < 12:
            return "low_contrast"
        gray = np.clip((gray - low) * (255 / (high - low)), 0, 255).astype(np.uint8)
        if cv2.Laplacian(gray, cv2.CV_32F).var() < 55:
            return "blur"
        # Keep distinct readings even when just one segment changes.
        key = (row.get("engine"), row.get("light"), row.get("value"))
        for previous, ref in self.recent:
            if previous != key:
                continue
            diff = cv2.absdiff(gray, ref)
            if diff.mean() < 9 and cv2.blur(diff, (7, 7)).max() < 100:
                return "duplicate"
        self.recent.append((key, gray))
        return "candidate"


class SampleWriter(QThread):
    saved = Signal(int)

    def __init__(self, folder: Path, fps, video_enabled=True, collect_misses=False):
        super().__init__()
        self.folder = folder
        self.fps = fps
        self.video_enabled = video_enabled
        self.collect_misses = collect_misses
        self.next_miss = 0.
        self.misses = 0
        # Queue small log records for every OCR result, but retain at most
        # twelve camera frames, including the one currently being encoded.
        self.pending = SimpleQueue()
        self.image_limit = 12
        self.queued = self.skipped = self.logged = 0
        self.next_image = None
        self.stopping = Event()
        self.error = ""
        self.count = 0
        self.candidates = 0

    def submit(self, frame, crop, row):
        if self.stopping.is_set():
            return
        received = row.get("received_monotonic")
        status = "saved"
        miss = self.collect_misses and crop is not None and row.get("value") is None
        early = received is not None and self.next_image is not None and received + 1e-9 < self.next_image
        extra = early and miss and received >= self.next_miss
        if early and not extra:
            status = "interval"
        else:
            if received is not None and not extra:
                period = 1 / self.fps
                if self.next_image is None or received-self.next_image >= period:
                    self.next_image = received
                self.next_image += period
            if self.queued - self.count >= self.image_limit:
                self.skipped += 1
                status = "busy"
            else:
                self.queued += 1
                if miss and received is not None:
                    self.next_miss = received + 1.
        if status != "saved":
            frame = crop = None
        self.pending.put((frame, crop, dict(row, image_status=status,
                                           extra_miss=bool(extra and status == "saved"))))

    def run(self):
        video = None
        count = 0
        review_filter = ReviewFilter()
        try:
            self.folder.mkdir(parents=True, exist_ok=False)
            with (self.folder / "samples.csv").open("x", encoding="utf-8-sig", newline="") as stream, \
                    (self.folder / "ocr.csv").open("x", encoding="utf-8-sig", newline="") as log:
                while not self.stopping.is_set() or not self.pending.empty():
                    try:
                        frame, crop, row = self.pending.get(timeout=.1)
                    except Empty:
                        continue
                    row["image"] = f"{count+1:06d}.png" if frame is not None else ""
                    row["lcd"] = f"{count+1:06d}_lcd.png" if crop is not None else ""
                    if not self.logged:
                        logger = csv.DictWriter(log, fieldnames=list(row))
                        logger.writeheader()
                    logger.writerow(row)
                    log.flush()
                    self.logged += 1
                    if frame is None:
                        continue
                    h, w = frame.shape[:2]
                    if video is None and self.video_enabled:
                        size = (w, h)
                        video = cv2.VideoWriter(str(self.folder / "preview.avi"),
                                                cv2.VideoWriter_fourcc(*"MJPG"), self.fps, size)
                    count += 1
                    row["review_status"] = review_filter.classify(crop, row)
                    ok, encoded = cv2.imencode(".png", frame, [
                        cv2.IMWRITE_PNG_COMPRESSION, 1,
                        cv2.IMWRITE_PNG_STRATEGY, cv2.IMWRITE_PNG_STRATEGY_RLE,
                    ])
                    if not ok:
                        raise OSError("원본 사진 인코딩 실패")
                    (self.folder / row["image"]).write_bytes(encoded.tobytes())
                    if crop is not None and not crop.save(str(self.folder / row["lcd"])):
                        raise OSError("LCD 사진 저장 실패")
                    if count == 1:
                        writer = csv.DictWriter(stream, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    stream.flush()
                    self.count = count
                    if row["review_status"] == "candidate":
                        self.candidates += 1
                        if row.get("value") is None:
                            self.misses += 1
                    if not row["extra_miss"] and video is not None and video.isOpened():
                        video.write(frame if (w,h) == size else cv2.resize(frame, size))
                    self.saved.emit(count)
                if not count:
                    self.error = "저장할 인식 결과가 없습니다."
                elif video is not None and not video.isOpened():
                    self.error = "영상 저장을 지원하지 않습니다. 사진과 CSV는 저장했습니다."
        except Exception as exc:
            self.error = f"파일 저장 실패 · {exc}"
        finally:
            self.stopping.set()
            if video is not None:
                video.release()


def digit_counts(folder, labels):
    """Only count confirmed labels with an available LCD crop for training."""
    counts = Counter()
    for image, answer in labels.items():
        if answer == "skip":
            continue
        if (folder / (Path(image).stem + "_lcd.png")).is_file():
            counts.update(c for c in answer if c in "0123456789")
    return counts


def session_history(roots):
    """Summarize immediate DYNO folders without loading photos or editing records."""
    records = []
    errors = []
    for root in set(roots):
        try:
            folders = [p for p in root.iterdir() if p.name.startswith("DYNO_") and p.is_dir()]
        except OSError:
            errors.append(str(root))
            continue
        for folder in folders:
            try:
                start = datetime.strptime(folder.name, "DYNO_%Y%m%d_%H%M%S_%f")
                log = folder / "ocr.csv"
                if not log.exists():
                    log = folder / "samples.csv"
                total = valid = 0
                with log.open(encoding="utf-8-sig", newline="") as stream:
                    for row in csv.DictReader(stream):
                        t = float(row["received_monotonic"])
                        if not isfinite(t) or (total and t < last):
                            raise ValueError
                        if not total:
                            first = t
                        last = t
                        total += 1
                        if row["value"] and isfinite(float(row["value"])):
                            valid += 1
                if not total:
                    raise ValueError
                records.append((start, folder, last - first, total, valid))
            except (OSError, csv.Error, KeyError, TypeError, ValueError):
                errors.append(str(folder))
    return sorted(records, reverse=True), errors


def load_samples(folder):
    with (folder / "samples.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or not {"image", "lcd", "value", "confidence", "engine"} <= rows[0].keys():
        raise ValueError("samples.csv가 있는 측정 폴더를 선택하세요.")
    path = folder / "labels.json"
    labels = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return rows, labels


def save_labels(folder, labels):
    tmp = folder / "labels.json.tmp"
    tmp.write_text(json.dumps(labels, indent=2), encoding="utf-8")
    tmp.replace(folder / "labels.json")


def export_review(folder, rows, labels):
    """Create a derived index without altering the original OCR log."""
    tmp = folder / "review.csv.tmp"
    with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*rows[0], "actual_kgf", "outcome"])
        writer.writeheader()
        for row in rows:
            answer = labels.get(row["image"])
            if answer is None or answer == "skip":
                outcome = "unlabeled" if answer is None else "unreadable"
                answer = ""
            elif not row["value"]:
                outcome = "missing"
            else:
                outcome = "correct" if float(answer) == float(row["value"]) else "wrong"
            writer.writerow(dict(row, actual_kgf=answer, outcome=outcome))
    tmp.replace(folder / "review.csv")


def metrics(rows, labels):
    valid = sum(bool(r["value"]) for r in rows)
    judged = correct = wrong = 0
    for row in rows:
        target = labels.get(row["image"])
        if target in (None, "skip"):
            continue
        judged += 1
        if row["value"]:
            if float(row["value"]) == float(target):
                correct += 1
            else:
                wrong += 1
    def rate(n, total):
        return f"{n/total:.1%} ({n}/{total})" if total else "—"
    return (f"사진 판독률 {rate(valid, len(rows))}    ·    정답 일치 {rate(correct, judged)}"
            f"    ·    오인식 {rate(wrong, judged)}    ·    미판독 {judged-correct-wrong}장")
