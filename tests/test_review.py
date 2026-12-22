import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import cv2
import numpy as np
from PySide6.QtWidgets import QApplication

from grip_force_analyzer.dataset import SampleWriter, load_samples, session_history
from grip_force_analyzer.ocr import _to_qimage
from grip_force_analyzer.ui.review import BatchLabels, ReviewPage, parse_label, pending_crops
from grip_force_analyzer.ui.main_window import MainWindow


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "측정"

    def test_history_mixed_sessions(self):
        old = self.folder / "DYNO_20261221_182759_268999"
        new = self.folder / "DYNO_20261222_182759_268999"
        broken = self.folder / "DYNO_20261223_182759_268999"
        broken.mkdir(parents=True)
        for folder in (old, new):
            folder.mkdir()
            (folder / "samples.csv").write_text(
                "image,lcd,engine,confidence,value,received_monotonic\n"
                "1.png,,DYNO-200,0.9,0,12\n", encoding="utf8")
        (new / "ocr.csv").write_text("received_monotonic,value\n12,0\n13,\n14,5.0\n", encoding="utf8")
        records, errors = session_history([self.folder, self.folder])
        self.assertEqual(errors, [str(broken)])
        self.assertEqual([r[1:] for r in records], [(new, 2, 3, 2), (old, 0, 1, 1)])
        page = ReviewPage()
        page.populate_history((records, errors))
        self.assertEqual(page.history.item(0, 4).text(), "66.7%")
        with patch("grip_force_analyzer.ui.review.QSettings"), patch("grip_force_analyzer.ui.review.GraphDetail") as graph:
            page.history.cellClicked.emit(0, 1)
            self.assertEqual(page.folder, new)
            self.assertEqual(graph.call_args.args[1], [(12, 0), (13, None), (14, 5)])

    def test_extra_failure_photo_does_not_change_regular_schedule(self):
        writer = SampleWriter(self.folder, 2, video_enabled=False, collect_misses=True)
        frame = np.zeros((48, 128, 3), np.uint8)
        crop = _to_qimage(frame)
        for i in range(13):
            writer.submit(frame, crop, dict(received_monotonic=i/10, engine="DYNO-200",
                                          confidence=.99, value=0 if i % 5 == 0 else None))
        writer.stopping.set()
        writer.start()
        self.assertTrue(writer.wait(10000))
        self.assertEqual(writer.logged, 13)
        rows, _ = load_samples(self.folder)
        self.assertEqual([float(r["received_monotonic"]) for r in rows], [0, .1, .5, 1, 1.1])
        self.assertEqual([r["extra_miss"] for r in rows], ["False","True","False","False","True"])

    def test_prioritize_rare_and_failed_without_duplicates(self):
        rows = [dict(image=str(i), lcd="crop.png", value=value) for i,value in
                enumerate(["0.00", "", "7.00", "8.00", "7.00", "7.00"])]
        rows[4]["review_status"] = "duplicate"
        labels = {"5": "7.00"}
        counts = {"0": 50, "7": 2, "8": 1}
        for mode, expected in [("rare", ["3","2"]), ("missing", ["1"]), ("all", ["3","2","1","0"])]:
            self.assertEqual([r["image"] for r in pending_crops(rows, labels, counts, mode)], expected)

    def test_busy_writer_keeps_ocr_and_graph(self):
        frame = np.zeros((48, 64, 3), np.uint8)
        writer = SampleWriter(self.folder, 5, video_enabled=False)
        # Hold the writer until more images than the buffer can hold arrive.
        for i in range(20):
            writer.submit(frame, None, dict(received_monotonic=i, engine="DYNO-200",
                                            confidence=0.9, value=i if i != 15 else None))
        self.assertFalse(writer.stopping.is_set())
        self.assertEqual(writer.skipped, 8)
        writer.stopping.set()
        writer.start()
        self.assertTrue(writer.wait(10000))
        self.assertFalse(writer.error, writer.error)
        self.assertEqual(len(load_samples(self.folder)[0]), 12)
        self.assertFalse((self.folder / "preview.avi").exists())
        with (self.folder / "ocr.csv").open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([int(row["received_monotonic"]) for row in rows], list(range(20)))
        self.assertTrue(all(r["image_status"] == "busy" and not r["image"] for r in rows[12:]))
        review = ReviewPage()
        review.open_session(self.folder)
        with patch("grip_force_analyzer.ui.review.GraphDetail") as graph:
            review.show_graph()
            points = graph.call_args.args[1]
            self.assertEqual(len(points), 20)
            self.assertEqual(points[15], (15, None))
            self.assertEqual(points[-1], (19, 19))

    def test_photo_rate_independent_of_ocr(self):
        writer = SampleWriter(self.folder, 5, video_enabled=False)
        frame = np.zeros((48, 64, 3), np.uint8)
        for i in range(30):
            writer.submit(frame, None, dict(received_monotonic=i/30, engine="DYNO-200",
                                            confidence=0.9, value=i))
        writer.stopping.set()
        writer.start()
        self.assertTrue(writer.wait(10000))
        self.assertEqual((writer.logged, writer.count, writer.skipped), (30, 5, 0))
        self.assertEqual([int(r["value"]) for r in load_samples(self.folder)[0]], [0, 6, 12, 18, 24])

    def test_capture(self):
        frame = np.full((64, 160, 3), 220, np.uint8)
        cv2.putText(frame, "3.95", (10, 50), 0, 1.6, (20, 20, 20), 4)
        crop = _to_qimage(frame)
        other = frame.copy()
        other[32:49, 73:78] = 0
        writer = SampleWriter(self.folder, 10)
        crops = [crop, crop, _to_qimage(cv2.GaussianBlur(frame, (23, 23), 5)),
                 None, _to_qimage(frame*0), _to_qimage(other), crop]
        for i, image in enumerate(crops):
            writer.submit(frame, image, dict(timestamp="UTC", received_monotonic=i,
                          engine="DYNO-200", confidence=0, value=None,
                          light="lit" if i == 6 else "unlit"))
        writer.stopping.set()
        writer.start()
        self.assertTrue(writer.wait(10000))
        self.assertEqual(writer.count, len(crops), writer.error)
        rows, labels = load_samples(self.folder)
        self.assertEqual([r["review_status"] for r in rows],
                         ["candidate", "duplicate", "blur", "no_lcd", "low_contrast",
                          "candidate", "candidate"])
        self.assertEqual(len(pending_crops(rows, labels)), 3)
        self.assertTrue(all((self.folder/r["image"]).exists() for r in rows))
        self.assertEqual(rows[-1]["received_monotonic"], "6")
        with patch.object(MainWindow, "refresh_cameras"):
            window = MainWindow()
            window.writer = writer
            window._capture_finished()
            self.assertIs(window.centralWidget().currentWidget(), window.review)
            self.assertTrue(window.review.batch_button.isEnabled())
            window.close()

    def test_batch_and_resume_old_session(self):
        self.folder.mkdir()
        csv = "image,lcd,engine,confidence,value\n" + "".join(
            f"{i}.png,lcd.png,DYNO-200,0.8,3.95\n" for i in range(9))
        (self.folder/"samples.csv").write_bytes(csv.encode())
        _to_qimage(np.zeros((32, 90, 3), np.uint8)).save(str(self.folder/"lcd.png"))
        rows, labels = load_samples(self.folder)
        dialog = BatchLabels(None, self.folder, pending_crops(rows, labels), labels)
        dialog.show()
        dialog.cards[0][4].click()
        dialog.cards[1][3].setText("520")
        dialog.cards[2][3].setText("x")
        dialog.cards[3][3].setText("1..2")
        dialog.save_button.click()
        self.assertFalse(labels)
        dialog.cards[3][3].clear()
        dialog.save_button.click()
        self.assertEqual(len(dialog.batch), 1)
        dialog.cards[0][3].setText("16,45")
        dialog.save_button.click()
        review = ReviewPage()
        review.open_session(self.folder)
        self.assertEqual(review.labels, {"0.png":"3.95", "1.png":"5.20",
                                         "2.png":"skip", "8.png":"16.45"})
        self.assertEqual(len(pending_crops(rows, review.labels)), 5)
        self.assertEqual((self.folder/"samples.csv").read_bytes(), csv.encode())

    def test_input(self):
        self.assertEqual(parse_label("005"), "0.05")
        self.assertEqual(parse_label("7"), "7.00")
        for text in ("-1", "1.345", "100.00", "o", "1..5"):
            with self.assertRaises(ValueError):
                parse_label(text)
