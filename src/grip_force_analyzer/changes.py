"""Pair by PC receipt time. No interpolation, time shifting or forward fill."""

from bisect import bisect_left
from statistics import correlation, StatisticsError


def difference(current, previous):
    if current is None or previous is None:
        return None
    return current - previous


def changes(samples, frames, count, adc=True, tolerance=.150):
    times = [f["received_monotonic"] for f in frames]
    last_used = -1
    previous = None
    rows = []
    for sample in samples:
        t = sample.received
        i = bisect_left(times, t)
        candidates = [j for j in (i-1, i) if last_used < j < len(times)
                      and abs(times[j]-t) <= tolerance]
        frame = None
        if candidates:
            last_used = min(candidates, key=lambda j: abs(times[j]-t))
            frame = frames[last_used]
        channels = sample.channels[:count]
        values = [r.adc if adc else r.value for r in channels]
        values += [None] * (count-len(values))
        if count > 1:
            values.append(sum(values) if None not in values else None)
        grip = frame["value"] if frame else None
        dt = t-previous[0] if previous else None
        row = {"time_s": t-samples[0].received, "interval_s": dt,
               "offset_ms": (frame["received_monotonic"]-t)*1000 if frame else None,
               "grip_kgf": grip}
        # Single A0 sketch samples every 100 ms. Don't bridge a lost sample.
        adjacent = dt is not None and 0 < dt <= (.18 if count == 1 else 1.25)
        row["delta_kgf"] = difference(grip, previous[1]) if adjacent else None
        if count == 1:
            row["adc1"] = values[0]
        for j, value in enumerate(values):
            name = f"FSR{j+1}" if j < count else "sum"
            row[name] = difference(value, previous[2][j]) if adjacent else None
        rows.append(row)
        previous = t, grip, values
    return rows


def pearson(rows, name):
    pairs = [(r["delta_kgf"], r[name]) for r in rows
             if r["delta_kgf"] is not None and r[name] is not None]
    if len(pairs) >= 3:
        try:
            return correlation(*zip(*pairs)), len(pairs)
        except StatisticsError:
            pass
    return None, len(pairs)
