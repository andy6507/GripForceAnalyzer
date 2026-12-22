"""Review original frames, annotate readings and compare OCR results."""

import csv
import json
import re
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QSettings, QThreadPool, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFileDialog,
    QLineEdit, QSpinBox, QMessageBox, QSizePolicy, QDialog, QGridLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QComboBox,
)

from grip_force_analyzer.dataset import digit_counts, export_review, load_samples, save_labels, metrics, session_history
from .graph_detail import GraphDetail, session_points


def parse_label(text):
    text = text.strip().replace(",", ".")
    if re.fullmatch(r"[0-9]{3,4}", text):
        text = text[:-2] + "." + text[-2:]
    if not re.fullmatch(r"[0-9]{1,2}(?:[.][0-9]{1,2})?", text):
        raise ValueError("5.20 또는 520 형식으로 입력하세요. 읽을 수 없으면 X를 입력하세요.")
    return f"{float(text):.2f}"


DIGIT_TARGET = 50


def pending_crops(rows, labels, counts=None, mode="all"):
    """Rank by the rarest predicted digit. Never treat a prediction as a label."""
    counts = counts or Counter()
    ranked = []
    for row in rows:
        if not row["lcd"] or row["image"] in labels or row.get("review_status", "candidate") != "candidate":
            continue
        value = row.get("value")
        if value in ("", None):
            if mode != "rare":
                ranked.append((DIGIT_TARGET, row))
            continue
        text = f"{float(value):.2f}"
        rarest = min((counts.get(d, 0) for d in text if d.isdigit()), default=DIGIT_TARGET)
        if mode == "all" or (mode == "rare" and rarest < DIGIT_TARGET):
            ranked.append((rarest if rarest < DIGIT_TARGET else DIGIT_TARGET+1, row))
    return [row for _, row in sorted(ranked, key=lambda pair: pair[0])]


class BatchLabels(QDialog):
    """Show only unreviewed picks. OCR suggestions require explicit acceptance."""

    def __init__(self, parent, folder, rows, labels):
        super().__init__(parent)
        self.folder, self.rows, self.labels = folder, rows, labels
        self.setWindowTitle("정답 일괄 입력 · DYNO-200")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("실제 값 입력 (5.20 또는 520) · X 판독 불가 · 빈칸 보류 · Enter 다음 칸"))
        grid = QGridLayout()
        layout.addLayout(grid)
        self.cards = []
        for i in range(8):
            card = QWidget()
            box = QVBoxLayout(card)
            image = QLabel()
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            image.setFixedSize(210, 88)
            title = QLabel()
            edit = QLineEdit()
            edit.setPlaceholderText("실제 값 (kgf)")
            edit.returnPressed.connect(lambda i=i: self.advance(i))
            use = QPushButton()
            use.setAutoDefault(False)
            use.clicked.connect(lambda checked=False, i=i: self.use_ocr(i))
            for widget in (title, image, edit, use):
                box.addWidget(widget)
            grid.addWidget(card, i // 4, i % 4)
            self.cards.append((card, image, title, edit, use))
        self.status = QLabel()
        layout.addWidget(self.status)
        self.save_button = QPushButton("저장 후 다음 묶음")
        self.save_button.setAutoDefault(False)
        self.save_button.clicked.connect(self.save_batch)
        layout.addWidget(self.save_button)
        self.show_batch()

    def show_batch(self):
        self.batch = self.rows[:len(self.cards)]
        for i, (card, image, title, edit, use) in enumerate(self.cards):
            card.setVisible(i < len(self.batch))
            edit.clear()
            if i >= len(self.batch):
                continue
            row = self.batch[i]
            light = {"lit": "조명 켜짐", "unlit": "조명 꺼짐"}.get(row.get("light"), "—")
            title.setText(f"{row['image']} · {light}")
            pix = QPixmap(str(self.folder / row["lcd"]))
            if pix.isNull():
                image.setText("사진을 열 수 없습니다")
            else:
                image.setPixmap(pix.scaled(image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
            use.setText(f"인식값 사용 {row['value']}" if row["value"] else "인식값 없음")
            use.setEnabled(bool(row["value"]) and not pix.isNull())
        self.status.setText(f"이번 검토에서 {len(self.rows)}장 남음")
        self.cards[0][3].setFocus()

    def advance(self, i):
        if i + 1 < len(self.batch):
            self.cards[i+1][3].setFocus()
        else:
            self.save_button.setFocus()

    def use_ocr(self, i):
        self.cards[i][3].setText(self.batch[i]["value"])
        self.advance(i)

    def save_batch(self):
        updates = {}
        for row, (_, _, _, edit, _) in zip(self.batch, self.cards):
            text = edit.text().strip()
            if not text:
                continue
            try:
                updates[row["image"]] = "skip" if text.lower() == "x" else parse_label(text)
            except ValueError as exc:
                self.status.setText(str(exc))
                edit.setFocus()
                return
        try:
            if updates:
                save_labels(self.folder, self.labels | updates)
        except OSError as exc:
            QMessageBox.warning(self, "일괄 저장 실패", str(exc))
            return
        self.labels.update(updates)
        self.rows = self.rows[len(self.batch):]
        if self.rows:
            self.show_batch()
        else:
            self.accept()

    def reject(self):
        if any(card[3].text().strip() for card in self.cards):
            if QMessageBox.question(self, "저장하지 않은 정답", "이번 묶음의 입력 내용을 버릴까요?") != QMessageBox.Yes:
                return
        super().reject()


class HistoryScan(QObject):
    finished = Signal(object)

    def __init__(self, roots):
        super().__init__()
        self.roots = roots

    def run(self):
        records, errors = session_history(self.roots)
        counts = {}
        for _, folder, *_ in records:
            path = folder / "labels.json"
            try:
                if path.is_file():
                    counts[folder] = digit_counts(folder, json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError, AttributeError):
                errors.append(str(path))
        self.finished.emit((records, errors, counts))


class ReviewPage(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.labels = {}
        self.picks = []
        self.counts = {}
        self.scan = None
        self.rescan = False
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.history_title = QLabel("측정 기록 목록")
        bar.addWidget(self.history_title, 1)
        refresh = QPushButton("목록 새로고침")
        refresh.clicked.connect(self.refresh_history)
        bar.addWidget(refresh)
        self.history = QTableWidget(0, 5)
        self.history.setHorizontalHeaderLabels(["측정 시작 일시", "측정 시간", "전체 기록", "인식 성공", "인식률"])
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().hide()
        self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.history.setAlternatingRowColors(True)
        self.history.setMaximumHeight(220)
        self.history.cellClicked.connect(self.select_record)
        layout.addWidget(self.history)
        top = QHBoxLayout()
        layout.addLayout(top)
        button = QPushButton("기록 열기")
        button.clicked.connect(self.choose)
        top.addWidget(button)
        self.path = QLabel("다른 위치에 저장한 기록은 ‘기록 열기’에서 측정 폴더를 선택하세요.")
        self.path.setWordWrap(True)
        top.addWidget(self.path, 1)
        self.graph_button = QPushButton("그래프 확대")
        self.graph_button.setEnabled(False)
        self.graph_button.clicked.connect(self.show_graph)
        top.addWidget(self.graph_button)
        self.batch_button = QPushButton("정답 일괄 입력")
        self.batch_button.setEnabled(False)
        self.batch_button.clicked.connect(self.batch_label)
        top.addWidget(self.batch_button)
        self.export_button = QPushButton("검토 결과 내보내기")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export)
        top.addWidget(self.export_button)
        self.summary = QLabel()
        layout.addWidget(self.summary)
        self.progress = QLabel()
        self.progress.setWordWrap(True)
        self.progress.setToolTip("목록 전체에서 정답과 LCD 사진이 모두 있는 숫자를 셉니다. 목표는 숫자별 50개입니다.")
        filters = QHBoxLayout()
        layout.addLayout(filters)
        filters.addWidget(self.progress, 1)
        filters.addWidget(QLabel("일괄 입력 대상"))
        self.filter = QComboBox()
        self.filter.addItem("전체 · 부족한 숫자 우선", "all")
        self.filter.addItem("부족한 숫자만", "rare")
        self.filter.addItem("미인식 사진만", "missing")
        filters.addWidget(self.filter)
        self.filter.currentIndexChanged.connect(self.update_picks)
        images = QHBoxLayout()
        layout.addLayout(images, 1)
        self.full, self.crop = QLabel(), QLabel()
        for label in (self.full, self.crop):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            label.setStyleSheet("background:#111827;color:#cbd5e1")
            images.addWidget(label)
        self.info = QLabel()
        layout.addWidget(self.info)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.index = QSpinBox()
        self.index.valueChanged.connect(self.render)
        controls.addWidget(self.index)
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("실제 악력 (예시 16.45)")
        self.answer.returnPressed.connect(self.annotate)
        controls.addWidget(self.answer)
        for title, action in (("저장 후 다음", self.annotate),
                              ("판독 불가", lambda: self.annotate(True)),
                              ("다음 미입력 사진", self.next_unlabeled)):
            button = QPushButton(title)
            button.clicked.connect(action)
            controls.addWidget(button)

    def refresh_history(self):
        if self.scan is not None:
            self.rescan = True
            return
        roots = {Path(__file__).resolve().parents[3], Path.cwd()}
        roots.update(Path(p) for p in QSettings().value("history/roots", [], type=list))
        if self.rows:
            roots.add(self.folder.parent)
        self.history_title.setText("측정 기록을 불러오는 중…")
        self.scan = HistoryScan(roots)
        self.scan.finished.connect(self.populate_history)
        QThreadPool.globalInstance().start(self.scan.run)

    @Slot(object)
    def populate_history(self, result):
        self.scan = None
        if self.rescan:
            self.rescan = False
            self.refresh_history()
            return
        records, errors = result[:2]
        if len(result) == 3:
            self.counts = result[2]
        if self.rows:
            self.counts[self.folder] = digit_counts(self.folder, self.labels)
        self.update_picks()
        title = f"측정 기록 {len(records)}개 · 행을 클릭하면 그래프가 열립니다. 시간은 일시정지 구간을 포함합니다."
        if errors:
            title += f"  ·  읽기 실패 {len(errors)}개"
        self.history_title.setText(title)
        self.history_title.setToolTip("\n".join(errors))
        self.history.setRowCount(len(records))
        self.history.clearSelection()
        for i, (start, folder, seconds, total, valid) in enumerate(records):
            cells = (start.strftime("%Y-%m-%d %H:%M:%S"), f"{seconds:,.1f}초",
                     f"{total:,}건", f"{valid:,}건", f"{valid/total:.1%}")
            for j, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(str(folder))
                self.history.setItem(i, j, item)
            self.history.item(i, 0).setData(Qt.ItemDataRole.UserRole, folder)
            if self.rows and folder == self.folder:
                self.history.selectRow(i)

    def select_record(self, row, column):
        folder = self.history.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if self.open_session(folder):
            self.show_graph()

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "측정 폴더 선택")
        if folder and self.open_session(Path(folder)):
            self.refresh_history()

    def batch_label(self):
        picks = self.picks
        if picks:
            dialog = BatchLabels(self, self.folder, picks, self.labels)
            dialog.exec()
            dialog.deleteLater()
            self.counts[self.folder] = digit_counts(self.folder, self.labels)
            self.render()

    def show_graph(self):
        try:
            log = self.folder / "ocr.csv"
            if log.exists():
                with log.open(encoding="utf-8-sig", newline="") as stream:
                    points = session_points(csv.DictReader(stream))
            else:
                points = session_points(self.rows)
            if not points:
                raise ValueError
            interval = float(self.rows[0].get("interval_ms") or 33) / 1000
        except (KeyError, ValueError, TypeError, OSError, csv.Error):
            QMessageBox.warning(self, "그래프를 열 수 없음", "카메라 시각 또는 인식값을 확인할 수 없습니다.")
            return
        GraphDetail(self, points, interval, title=self.folder.name).show()

    def open_session(self, folder):
        try:
            rows, labels = load_samples(folder)
        except (ValueError, OSError, csv.Error) as exc:
            QMessageBox.warning(self, "기록 열기 실패", str(exc))
            return False
        if folder.name.startswith("DYNO_"):
            settings = QSettings()
            roots = settings.value("history/roots", [], type=list)
            if str(folder.parent) not in roots:
                settings.setValue("history/roots", roots + [str(folder.parent)])
        self.folder, self.rows, self.labels = folder, rows, labels
        self.counts[folder] = digit_counts(folder, labels)
        self.graph_button.setEnabled("received_monotonic" in rows[0])
        self.export_button.setEnabled(True)
        self.path.setText(str(folder))
        self.index.setRange(1, len(rows))
        self.index.setSuffix(f" / {len(rows)}")
        self.index.setValue(1)
        self.render()
        return True

    def export(self):
        try:
            export_review(self.folder, self.rows, self.labels)
        except OSError as exc:
            QMessageBox.warning(self, "내보내기 실패", str(exc))
            return
        self.info.setText(f"저장 완료 · {self.folder / 'review.csv'}")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_history()
        self.render()

    def render(self):
        if not self.rows:
            return
        row = self.rows[self.index.value()-1]
        for label, key in ((self.full, "image"), (self.crop, "lcd")):
            pix = QPixmap(str(self.folder / row[key])) if row[key] else QPixmap()
            if pix.isNull():
                label.setText("LCD 미감지" if not row[key] else "사진을 열 수 없습니다")
            else:
                label.setPixmap(pix.scaled(label.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        saved = self.labels.get(row["image"], "")
        self.answer.setText("" if saved == "skip" else saved)
        status = {"candidate": "검토 후보", "blur": "흐림", "no_lcd": "LCD 미감지",
                  "duplicate": "중복", "low_contrast": "대비 부족"}.get(row.get("review_status"), "원본")
        answer = "판독 불가" if saved == "skip" else saved or "—"
        self.info.setText(f"{row['engine']} · {status} · 인식값 {row['value'] or '—'} kgf   ·   "
                          f"신뢰도 {float(row['confidence']):.0%}   ·   정답 {answer}")
        self.summary.setText(metrics(self.rows, self.labels))
        self.update_picks()

    def update_picks(self):
        counts = Counter()
        for session in self.counts.values():
            counts.update(session)
        self.picks = pending_crops(self.rows, self.labels, counts, self.filter.currentData())
        remaining = len(self.picks)
        self.batch_button.setEnabled(remaining > 0)
        self.batch_button.setText(f"정답 일괄 입력 ({remaining}장)")
        digits = "0123456789"
        totals = "   ".join(f"{n}번 {counts[n]}개" for n in digits)
        rare = sorted((d for d in digits if counts[d] < DIGIT_TARGET), key=lambda d: counts[d])
        self.progress.setText(f"전체 LCD 정답 수 · {totals}\n"
                              f"우선 수집 ({DIGIT_TARGET}개 미만) · {', '.join(rare) or '목표 달성'}")

    def annotate(self, skip=False):
        if not self.rows:
            return
        value = self.answer.text().strip()
        key = self.rows[self.index.value()-1]["image"]
        updated = dict(self.labels)
        try:
            updated[key] = "skip" if skip else parse_label(value)
            save_labels(self.folder, updated)
        except ValueError:
            self.info.setText("실제 값(5.20 또는 520)을 입력하거나 판독 불가를 선택하세요.")
            return
        except OSError as exc:
            QMessageBox.warning(self, "정답 저장 실패", str(exc))
            return
        self.labels = updated
        self.counts[self.folder] = digit_counts(self.folder, updated)
        self.next_unlabeled()
        self.answer.setFocus()

    def next_unlabeled(self):
        for offset in range(len(self.rows)):
            i = (self.index.value()+offset) % len(self.rows)
            if self.rows[i]["image"] not in self.labels:
                self.index.setValue(i+1)
                return
        self.render()
