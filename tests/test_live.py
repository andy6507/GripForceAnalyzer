import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import cv2
import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from grip_force_analyzer.ocr import OcrWorker
from grip_force_analyzer.seven_segment import find_lcd, LcdTracker
from grip_force_analyzer.ui.main_window import MainWindow, VideoPreview
from grip_force_analyzer.ui.live_plot import plot_samples


class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_flow_moves_bezel_and_reads_new_pixels_then_expires(self):
        frame = np.random.default_rng(2).integers(0, 255, (240, 400, 3), np.uint8)
        frame[80:160, 100:300] = 35
        tracker = LcdTracker()
        tracker.remember(frame, [(100,159), (100,80), (299,80), (299,159)], frame[80:160,100:300])
        moved = cv2.warpAffine(frame, np.float32([[1,0,6], [0,1,4]]), (400,240))
        moved[110:145, 180:225] = 250
        for _ in range(3):
            crop, box, outline = tracker.locate(moved)
            self.assertAlmostEqual(box[0], 106, delta=2)
            self.assertAlmostEqual(box[1], 84, delta=2)
            self.assertGreater(crop[40,100,0], 240)
        self.assertIsNone(tracker.locate(moved))

    def test_rotated_lcd_tracking_and_mirror(self):
        frame = np.zeros((440, 800, 3), np.uint8)
        preview = VideoPreview()
        preview.resize(400, 220)
        background = QImage(800, 440, QImage.Format.Format_RGB32)
        background.fill(0)
        preview.set_frame(background)
        for angle in (-25, 0, 25):
            frame.fill(0)
            expected = cv2.boxPoints(((510, 225), (230, 90), angle))
            cv2.fillConvexPoly(frame, expected.astype(np.int32), (100, 240, 10))
            bounds = None
            for _ in range(2):
                outline = []
                crop, bounds = find_lcd(frame, bounds, outline=outline)
                self.assertGreater(crop.shape[1], crop.shape[0])
                self.assertEqual(len(outline), 4)
                for corner in expected:
                    self.assertLess(np.linalg.norm(np.array(outline)-corner, axis=1).min(), 4)
            preview.show_detection(outline)
            for mirror in (False, True):
                preview.mirrored = mirror
                image = preview.grab().toImage()
                for x, y in outline:
                    px = round(400-x/2 if mirror else x/2)
                    self.assertTrue(any(image.pixelColor(px+dx, round(y/2)+dy).green() > 160
                                        for dx in range(-2,3) for dy in range(-2,3)))
        find_lcd(np.zeros_like(frame), bounds, outline=outline)
        self.assertEqual(outline, [])
        preview.close()

    def test_bridges_are_short_bounded_and_display_only(self):
        data = [(0, 0), (.04, 1), (.08, None), (.16, 4), (.20, None), (.50, 3), (.56, None)]
        original = list(data)
        self.assertEqual(list(plot_samples(data, True, .033)),
                         [(0, 0, None), (.04, 1, "solid"), (.16, 4, "dashed"), (.50, 3, None)])
        self.assertEqual(list(plot_samples(data, False, .033))[2], (.16, 4, None))
        self.assertEqual(data, original)

    @patch.object(MainWindow, "refresh_cameras")
    def test_busy_ticks_coalesce(self, _):
        ui = MainWindow()
        ui.camera_thread = Mock()
        ui.camera_thread.frame_after.return_value = (4, np.zeros((10,10,3), np.uint8), 1., "utc")
        ui.ocr_ready = True
        ui.ocr_timer.start(33)
        ui.ocr_busy = True
        ui.pending_sample = (None, None, {"received_monotonic": 0.})
        for _ in range(3):
            ui._request_ocr()
        ui.camera_thread.frame_after.assert_not_called()
        ui._ocr_result_received(None, 0., 1., "utc", "waiting", ui.roi_generation, {})
        ui.camera_thread.frame_after.assert_called_once()
        self.assertEqual(ui.last_ocr_frame, 4)
        self.assertFalse(ui.ocr_due)
        ui.camera_thread = None
        ui.close()

    def test_fast_and_debug_match_and_missing_stays_missing(self):
        frame = np.full((80, 200, 3), 140, np.uint8)
        worker = OcrWorker()
        results = []
        worker.result_ready.connect(lambda *args: results.append(args))
        with patch("grip_force_analyzer.ocr.find_lcd", return_value=(frame,(0,0,200,80))), \
                patch("grip_force_analyzer.ocr.digit_cnn.predict", return_value=("130", .97)), \
                patch.object(worker, "_ssd_candidates", side_effect=AssertionError):
            for detailed in (False, True):
                worker.recognize(frame, None, 3, 0, 0, "DYNO-200", detailed)
        with patch("grip_force_analyzer.ocr.find_lcd", return_value=(None, None)):
            worker.recognize(frame, None, 3, 0, 0, "DYNO-200")
        self.assertEqual([r[0] for r in results], [1.30, 1.30, None])
        self.assertEqual(len(results[0][-1]["images"]), 1)
        self.assertEqual(len(results[1][-1]["images"]), 4)
        self.assertIsNone(worker.previous_box)
