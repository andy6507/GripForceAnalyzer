import csv
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from grip_force_analyzer.arduino import SerialReader
from grip_force_analyzer.changes import changes, pearson
from grip_force_analyzer.fsr import parse_line, Sample, total
from grip_force_analyzer.ui.main_window import MainWindow
from grip_force_analyzer.ui.fsr_panel import FsrPanel


LINE = "[1] 0.000 kgf (ADC=0)  |  [2] <0.050 kgf (ADC=18)  |  [3] -- kgf (ADC=1023)"


def sample(t, value):
    raw = f"[1] {value:.3f} kgf (ADC={value*10}) | [2] 0.000 kgf (ADC=0)"
    return Sample("utc", t, raw, parse_line(raw))


class SensorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @patch.object(FsrPanel, "search")
    def test_a0_axis_zoom(self, _):
        panel = FsrPanel()
        for i, value in enumerate((400, 405, 410)):
            panel.display(Sample("utc", i*.1, str(value), parse_line(str(value))))
        self.assertFalse(panel.auto_scale.isHidden())
        self.assertEqual(panel.plot.vertical_range(), (390, 420))
        panel.auto_scale.setChecked(False)
        self.assertEqual(panel.plot.vertical_range(), (0, 1023))
        panel.auto_scale.setChecked(True)
        panel.display(Sample("utc", 11., "0", parse_line("0")))
        self.assertEqual(panel.plot.vertical_range(), (0, 20))
        panel.display(Sample("utc", 22., "1023", parse_line("1023")))
        self.assertEqual(panel.plot.vertical_range(), (1003, 1023))
        panel.plot.grab()
        panel.display(sample(23., 1))
        self.assertTrue(panel.auto_scale.isHidden())
        self.assertEqual(panel.plot.vertical_range(), (0, 1))

    def test_parser(self):
        for value in (0, 123, 1023):
            raw = parse_line(f"{value}\r\n")
            self.assertEqual(len(raw), 1)
            self.assertEqual(raw[0].adc, value)
            self.assertIsNone(raw[0].ohms)
            self.assertIsNone(total(raw))
        for invalid in ("-1", "1024", "1.2", "ADC=2", "1 2", "12abc"):
            with self.assertRaises(ValueError):
                parse_line(invalid)
        ch = parse_line(LINE)
        self.assertEqual([x.value for x in ch], [0., None, None])
        self.assertIsNone(ch[0].ohms)
        self.assertAlmostEqual(ch[1].ohms, 10000*(1023/18-1))
        self.assertEqual(ch[2].ohms, 0.)
        self.assertIsNone(total(ch))
        for line in ("", LINE.replace("1023", "1024"), LINE.replace("[2]", "[1]"), LINE+"..."):
            with self.assertRaises(ValueError):
                parse_line(line)

    def test_serial_fragments_and_release(self):
        worker = SerialReader("COM9", 9600)
        data = []
        worker.sample.connect(data.append)
        with patch("grip_force_analyzer.arduino.serial.Serial") as serial:
            device = serial.return_value.__enter__.return_value
            chunks = iter([b"wrong\n", LINE[:13].encode(), b"", LINE[13:].encode()+b"\r\n"])
            def read(*args, **kwargs):
                chunk = next(chunks, None)
                if chunk is None:
                    worker.requestInterruption()
                return chunk or b""
            device.read_until.side_effect = read
            worker.start()
            self.assertTrue(worker.wait(3000))
            self.app.processEvents()
            serial.return_value.__exit__.assert_called_once()
        self.assertEqual([s.raw for s in data], [LINE])
        self.assertTrue(data[0].timestamp.endswith("+00:00"))

    @patch.object(MainWindow, "refresh_cameras")
    def test_raw_a0_comparison(self, _):
        ui = MainWindow()
        self.addCleanup(ui.close)
        self.addCleanup(setattr, ui.changes, "saved", True)
        self.addCleanup(setattr, ui.changes, "start_time", None)
        ui.fsr.a2.setChecked(False)
        ui.fsr.display(Sample("utc", 1, "0", parse_line("0")))
        ui.ocr_timer.start(10000)
        with patch("grip_force_analyzer.ui.main_window.perf_counter", return_value=1):
            ui._toggle_comparison()
        ui.ocr_timer.stop()
        page = ui.changes
        self.assertEqual(page.count, 1)
        t = page.start_time
        for dt, adc, grip in [(0,0,0.), (.1,20,1.), (.2,60,3.), (.3,120,6.), (.5,140,7.), (.6,150,None)]:
            ui.fsr.display(Sample("utc", t+dt, str(adc), parse_line(str(adc))))
            page.add_frame(dict(received_monotonic=t+dt+.01, value=grip))
        self.assertEqual(ui.fsr.plot.points[-1][1], [150])
        self.assertEqual(ui.fsr.rows[0][1].text(), "150")
        self.assertTrue(ui.fsr.a2.isHidden())
        ui._end_comparison()
        self.assertFalse(page.mode.isEnabled())
        self.assertEqual(page.sensor.count(), 1)
        self.assertEqual(page.scatter.pairs, [(20,1), (40,2), (60,3)])
        self.assertAlmostEqual(pearson(page.rows, "FSR1")[0], 1.)
        self.assertIsNone(page.rows[4]["FSR1"])
        self.assertIsNone(page.rows[5]["delta_kgf"])
        self.assertNotIn("sum", page.rows[0])
        page.timeline.grab()
        with TemporaryDirectory() as folder, patch("grip_force_analyzer.ui.changes_page.QFileDialog.getExistingDirectory", return_value=folder):
            page.save()
            with next(Path(folder).glob("*/fsr.csv")).open(encoding="utf-8-sig") as stream:
                last = list(csv.DictReader(stream))[-1]
                self.assertEqual([last[k] for k in ("raw", "adc1", "fsr1", "resistance1")], ["150","150","",""])
        self.assertTrue(page.start(2))
        self.assertTrue(page.mode.isEnabled())
        ui._end_comparison()

    def test_deltas(self):
        samples = [sample(i*.55, v) for i,v in enumerate([1, 2, 4, 7, 11])]
        frames = [dict(received_monotonic=s.received+.01, value=s.channels[0].value*2) for s in samples]
        rows = changes(samples, frames, 2)
        self.assertAlmostEqual(pearson(rows, "FSR1")[0], 1.)
        self.assertEqual(pearson(rows, "FSR2"), (None, 4))
        self.assertEqual(rows[1]["sum"], 10)
        frames[1]["value"] = None
        frames[-1]["received_monotonic"] += .3
        rows = changes(samples, frames, 2)
        self.assertEqual([r["delta_kgf"] for r in rows], [None,None,None,6,None])
        self.assertEqual(pearson(rows, "FSR1"), (None,1))
        self.assertEqual(changes(samples[:1]+samples[-1:], frames, 2)[-1]["FSR1"], None)

    @patch.object(MainWindow, "refresh_cameras")
    def test_dashboard_export(self, _):
        ui = MainWindow()
        self.addCleanup(ui.close)
        ui.fsr.a2.setChecked(False)
        ui.changes.start(2)
        t = ui.changes.start_time
        for i in range(4):
            ui.fsr.display(sample(t+i*.55, i*i))
            ui.changes.add_frame(dict(received_monotonic=t+i*.55, value=i*i, timestamp="utc"))
        self.assertEqual(ui.fsr.sum_label.text(), "합계   9.000")
        ui._end_comparison()
        self.assertEqual(ui.changes.table.rowCount(), 4)
        self.assertEqual(ui.changes.scatter.pairs, [(10,1), (30,3), (50,5)])
        ui.changes.scatter.grab()
        ui.changes.sensor.setCurrentText("sum")
        ui.changes.mode.setCurrentIndex(1)
        self.assertEqual(ui.changes.scatter.pairs, [(1,1), (3,3), (5,5)])
        ui.changes.mode.setCurrentIndex(0)
        with TemporaryDirectory() as folder, patch("grip_force_analyzer.ui.changes_page.QFileDialog.getExistingDirectory", return_value=folder):
            ui.changes.save()
            files = list(Path(folder).glob("*/*.csv"))
            self.assertEqual({p.name for p in files}, {"fsr.csv","ocr.csv","changes_adc.csv"})
            for file in files:
                with file.open(encoding="utf-8-sig") as stream:
                    self.assertEqual(len(list(csv.DictReader(stream))), 4)
