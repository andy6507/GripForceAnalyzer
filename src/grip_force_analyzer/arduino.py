"""Serial I/O only. All timestamps refer to the PC, not the ADC scan."""

from datetime import datetime, timezone
import logging
from time import perf_counter

from PySide6.QtCore import QThread, Signal
import serial
from serial.tools import list_ports

from .fsr import Sample, parse_line


class PortScan(QThread):
    found = Signal(object)
    failed = Signal(str)

    def run(self):
        try:
            self.found.emit(sorted(list_ports.comports()))
        except Exception as exc:
            logging.exception("COM port scan failed")
            self.failed.emit(str(exc))


class SerialReader(QThread):
    sample = Signal(object)
    status = Signal(str)
    failed = Signal(str)

    def __init__(self, port, baud):
        super().__init__()
        self.port = port
        self.baud = baud

    def run(self):
        try:
            with serial.Serial(self.port, self.baud, timeout=.1) as device:
                self.status.emit("연결됨 · 데이터 수신 대기 중")
                buffer = bytearray()
                discard = False
                last = perf_counter()
                while not self.isInterruptionRequested():
                    chunk = device.read_until(b"\n", size=256)
                    now = perf_counter()
                    if now-last > 3:
                        self.status.emit("데이터 없음 · 통신 속도와 Arduino 코드를 확인하세요")
                        last = now
                    if not chunk:
                        continue
                    buffer.extend(chunk)
                    if len(buffer) > 256:
                        discard = True
                        buffer.clear()
                    if not chunk.endswith(b"\n"):
                        continue
                    utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                    raw = bytes(buffer)
                    buffer.clear()
                    if discard:
                        discard = False
                        self.status.emit("시리얼 데이터 형식 오류")
                        continue
                    try:
                        line = raw.decode("ascii").rstrip("\r\n")
                        if not line.strip():
                            continue
                        channels = parse_line(line)
                    except ValueError:
                        self.status.emit("수신 오류 · 통신 속도와 Arduino 코드를 확인하세요")
                        continue
                    last = now
                    self.sample.emit(Sample(utc, now, line, channels))
        except Exception as exc:
            logging.exception("Serial connection failed on %s", self.port)
            self.failed.emit(str(exc))
