import unittest
from unittest.mock import patch

import numpy as np

from grip_force_analyzer import digit_cnn
from grip_force_analyzer.seven_segment import find_portrait_lcd
from grip_force_analyzer.ocr import _dyno_value
from train_digits import synthetic


class DigitModelTests(unittest.TestCase):
    def test_retry_with_shadow_and_conflict(self):
        crop = np.full((80, 200, 3), 85, np.uint8)
        good, bad, missing = ("705", .95), ("105", .99), ("?", 0.)
        for votes, expected in [
            ([good]*3 + [missing]*3, ("705", .95, "위치 보정", 3)),
            ([good]*3 + [missing]*2 + [bad], None),
            ([good]*2 + [missing]*4 + [good], ("705", .95, "위치·조명 보정", 3)),
            ([good]*2 + [missing]*4 + [bad], None),
        ]:
            with patch.object(digit_cnn, "predict", side_effect=votes):
                self.assertEqual(digit_cnn.retry(crop), expected)
        self.assertTrue(np.all(crop == 85))

    def test_contrast_retries_must_agree(self):
        frame = np.full((80, 200, 3), 90, np.uint8)
        cells = np.ones((4, 40, 20), np.float32)
        scores = np.zeros((4, 11))
        for last, expected in [(("540", .94), ("540", .94)),
                               (("590", .99), ("?", 0.)), (("540", .72), ("?", 0.))]:
            with patch.object(digit_cnn, "digit_images", return_value=cells), \
                    patch.object(digit_cnn, "probabilities", return_value=scores), \
                    patch.object(digit_cnn, "_check_strokes",
                                 side_effect=[("?", 0.), ("540", .98), last]):
                self.assertEqual(digit_cnn.predict(frame), expected)

    def test_phone_padding_only_affects_detection(self):
        frame = np.zeros((360, 640, 3), np.uint8)
        frame[:, 180:460] = 180
        frame[110:190, 180:390] = 60
        frame[120:180, 245:255] = 10
        frame[120:180, 295:305] = 10
        original = frame.copy()
        crop, box = find_portrait_lcd(frame)
        self.assertIsNotNone(crop)
        self.assertAlmostEqual(box[0], 180, delta=3)
        self.assertAlmostEqual(box[1], 110, delta=3)
        np.testing.assert_array_equal(frame, original)
        self.assertEqual(find_portrait_lcd(frame[:, 180:460]), (None, None))
        self.assertEqual(find_portrait_lcd(frame*0), (None, None))

    def test_weights_and_class_order(self):
        rng = np.random.default_rng(0)
        cells = np.stack([synthetic(i, rng) for i in range(11)])
        scores = digit_cnn.probabilities(cells)
        np.testing.assert_array_equal(scores.argmax(1), np.arange(11))
        np.testing.assert_allclose(scores.sum(1), 1, atol=1e-5)

    def test_empty_and_tiny_are_not_readings(self):
        for shape in ((80, 200, 3), (16, 47, 3)):
            crop = np.full(shape, 128, np.uint8)
            self.assertEqual(digit_cnn.predict(crop), ("?", 0.))

    def test_digit_slots(self):
        crop = np.zeros((80, 200, 3), np.uint8)
        for digits, expected in [([10, 1, 3, 0], 1.30), ([1, 7, 5, 9], 17.59),
                                 ([10, 1, 10, 0], None)]:
            cells = np.zeros((4, 40, 20), np.float32)
            for cell, digit in zip(cells, digits):
                if digit != 10:
                    for (x, y), bit in zip(digit_cnn.PROBES, tuple(digit_cnn.PATTERNS)[digit]):
                        if bit == "1":
                            cell[max(0,y-2):y+3, x-2:x+3] = 1
            with patch.object(digit_cnn, "digit_images", return_value=cells), \
                    patch.object(digit_cnn, "probabilities", return_value=np.eye(11)[digits]):
                text, _ = digit_cnn.predict(crop)
                self.assertEqual(_dyno_value(text), expected)
