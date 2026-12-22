import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from grip_force_analyzer.ui.graph_detail import GraphDetail, session_points
from grip_force_analyzer.ui.main_window import MainWindow


class GraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_receipt_time_and_missing(self):
        rows = [
            dict(received_monotonic="15.7", ocr_monotonic="15.8", value="0"),
            dict(received_monotonic="15.8", ocr_monotonic="16.4", value="", actual_kgf="5.40"),
        ]
        self.assertEqual(session_points(rows), [(15.7, 0.), (15.8, None)])
        with self.assertRaises(ValueError):
            session_points(rows[::-1])
        with self.assertRaises(ValueError):
            session_points([dict(received_monotonic="nan", value="1.0")])

    def test_drag_wheel_scroll_and_readout(self):
        samples = [(100 + i/10, None if i == 20 else i/100) for i in range(101)]
        dialog = GraphDetail(None, samples, .1)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        chart = dialog.chart
        button = Qt.MouseButton.LeftButton
        QTest.mousePress(chart, button, pos=chart.position(4, .4).toPoint())
        QTest.mouseRelease(chart, button, pos=chart.position(1, .1).toPoint())
        self.assertAlmostEqual(chart.span, 3., delta=.04)
        self.assertIn("유효", dialog.stats.text())
        self.assertLess(chart.high - chart.low, .5)
        QTest.mouseMove(chart, chart.position(2., .2).toPoint())
        self.assertIn("결측", dialog.status.text())
        QTest.keyClick(chart, Qt.Key.Key_Right)
        self.assertIn("0.21 kgf", dialog.status.text())
        self.assertNotIn("Δ", dialog.status.text())
        QTest.keyClick(chart, Qt.Key.Key_Right)
        self.assertIn("Δ +0.01 kgf", dialog.status.text())
        center = chart.area().center()
        wheel = QWheelEvent(center, QPointF(chart.mapToGlobal(center.toPoint())),
                            QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
        self.app.sendEvent(chart, wheel)
        self.assertLess(chart.span, 2.5)
        dialog.scroll.setValue(5000)
        self.assertAlmostEqual(chart.left, 5.)
        dialog.zero.click()
        self.assertEqual(chart.low, 0.)
        QTest.mouseDClick(chart, button, pos=center.toPoint())
        self.assertEqual(chart.span, 10.)
        self.assertEqual(chart.visible[20], (2., None))

    @patch.object(MainWindow, "refresh_cameras")
    def test_snapshot_is_independent_of_collection(self, _):
        ui = MainWindow()
        self.addCleanup(ui.close)
        for t in range(70):
            ui.plot.add(t, None)
        ui.show_graph()
        dialog = ui.findChild(GraphDetail)
        self.assertFalse(dialog.isModal())
        self.assertEqual(dialog.chart.span, 60.)
        self.assertIn("인식값이 없습니다", dialog.stats.text())
        ui.plot.add(70., 0.)
        self.assertIsNone(dialog.chart.visible[-1][1])
        self.assertEqual(len(ui.plot.points), 61)
        dialog.close()
