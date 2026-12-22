"""Decode a raw UNO A0 count or the indexed multi-sensor sketch."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Reading:
    text: str | None
    adc: int

    @property
    def value(self):
        return None if self.text in (None, "--", "<0.050") else float(self.text)

    @property
    def ohms(self):
        return 10000 * (1023 / self.adc - 1) if self.adc and self.text is not None else None


@dataclass(frozen=True)
class Sample:
    timestamp: str
    received: float
    raw: str
    channels: tuple[Reading, ...]


FIELD = re.compile(r"\[([123])\]\s*(--|<0\.050|[0-9]{1,3}(?:\.[0-9]{1,3})?)\s*kgf\s*\(ADC=([0-9]{1,4})\)")


def parse_line(line):
    if re.fullmatch(r"[0-9]{1,4}", line.strip()) and int(line) <= 1023:
        return (Reading(None, int(line)),)
    fields = line.strip().split("|")
    if len(fields) not in (2, 3):
        raise ValueError("Expected A0 ADC (0-1023) or two or three indexed channels")
    readings = []
    for i, field in enumerate(fields, 1):
        m = FIELD.fullmatch(field.strip())
        if not m or int(m[1]) != i or int(m[3]) > 1023:
            raise ValueError(f"Invalid FSR{i} field")
        readings.append(Reading(m[2], int(m[3])))
    return tuple(readings)


def total(channels):
    values = [r.value for r in channels]
    return sum(values) if values and None not in values else None
