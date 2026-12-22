"""DYNO-200 digit crops and small CPU classifier. Training is offline."""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .seven_segment import has_backlight, PATTERNS


MODEL = Path(__file__).with_name("dyno_digits.npz")
MIN_SCORE = .75
CENTERS = (.18, .39, .59, .79)
PROBES = ((10, 2), (16, 10), (16, 30), (10, 37), (4, 30), (4, 10), (10, 20))


def _percentile(values, fraction):
    """Linear quantile for the small, finite pixel arrays used by the CNN."""
    flat = values.flatten()
    index = (flat.size - 1) * fraction
    lower = int(index)
    flat.partition((lower, lower+1))
    return float(flat[lower]) + (index-lower) * (float(flat[lower+1]) - float(flat[lower]))


def digit_images(crop, *, green_only=False, contrast=None):
    h, w = crop.shape[:2]
    if w < 96 or h < 32 or not 1.9 <= w/h <= 3.5:
        return None
    # Preserve the top and bottom bars. Subtract the local LCD background
    # before scaling contrast so a shadow doesn't turn a zero into an eight.
    lit = has_backlight(crop)
    gray = (cv2.addWeighted(crop[:, :, 0], .32, crop[:, :, 1], .68, 0)
            if lit else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))
    if green_only:
        gray = crop[:, :, 1]
    gray = cv2.resize(gray, (200, 80), interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    if contrast:
        tiles, diameter = contrast
        gray = cv2.createCLAHE(3., (tiles, 8)).apply(gray)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
    else:
        kernel = np.ones((21, 21), np.uint8)
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    cells = []
    for center in CENTERS:
        x = round(center * 200)
        cell = cv2.resize(dark[:, x-20:x+20], (20, 40), interpolation=cv2.INTER_AREA)
        cells.append(cell.astype(np.float32))
    cells = np.stack(cells)
    scale = _percentile(cells[1:, 2:-2], .94)
    if scale < 8:
        return None
    return np.clip((cells / np.float32(scale) - .16) / .76, 0, 1)


@lru_cache(maxsize=1)
def weights():
    with np.load(MODEL, allow_pickle=False) as archive:
        return tuple(archive[str(i)] for i in range(4))


def probabilities(cells):
    # Conv(5x5, stride 2), ReLU, 2x2 max pool, linear. No torch import in Qt.
    kernels, bias, linear, offset = weights()
    padded = np.pad(cells, ((0, 0), (2, 2), (2, 2)))
    patches = np.lib.stride_tricks.sliding_window_view(padded, (5, 5), axis=(1, 2))
    features = patches[:, ::2, ::2].reshape(-1, 25) @ kernels.reshape(-1, 25).T + bias
    pooled = features.reshape(len(cells), 10, 2, 5, 2, -1).max(axis=(2, 4))
    flat = np.maximum(pooled, 0).transpose(0, 3, 1, 2).reshape(len(cells), -1)
    logits = flat @ linear.T + offset
    scores = np.exp(logits - logits.max(axis=1, keepdims=True))
    return scores / scores.sum(axis=1, keepdims=True)


def predict(crop):
    cells = digit_images(crop)
    if cells is None:
        return "?", 0.
    scores = probabilities(cells)
    lit = has_backlight(crop)
    result = _check_strokes(crop, cells, scores, lit)
    if result[1] >= MIN_SCORE:
        return result

    if lit:
        # A slightly displaced slot can confuse left and right bars. Only
        # accept a realigned reading if the original strokes independently agree.
        text = ""
        for i, cell in enumerate(cells):
            if i == 0 and scores[i, 10] > .95 and np.mean(cell[7:33] > .5) < .10:
                continue
            bars = _bars(cell)
            if any(.25 < level < .65 for level in bars):
                return result
            text += PATTERNS.get("".join("1" if b >= .65 else "0" for b in bars), "?")
        if "?" in text:
            return result
        for shift in (-2, 2):
            moved = cv2.warpAffine(crop, np.float32([[1, 0, shift*crop.shape[1]/100], [0, 1, 0]]),
                                   crop.shape[:2][::-1], borderMode=cv2.BORDER_REPLICATE)
            aligned = digit_images(moved)
            if aligned is not None:
                candidate = _check_strokes(moved, aligned, probabilities(aligned), True)
                if candidate[0] == text and candidate[1] >= .9:
                    return candidate
        return result

    corrected = _normalize_shadow(crop, scores)
    if corrected is not None:
        return corrected

    # A reflection can obscure a single stroke. Only accept a contrast retry
    # when both tile sizes pass the stroke checks and agree on every digit.
    matches = []
    for contrast in ((8, 25), (16, 23)):
        adjusted = digit_images(crop, contrast=contrast)
        if adjusted is None:
            return result
        text, score = _check_strokes(crop, adjusted, probabilities(adjusted), False)
        if score < .90:
            return result
        matches.append((text, score))
    if matches[0][0] == matches[1][0]:
        return text, min(matches[0][1], matches[1][1])
    return result


def retinex(crop):
    """Remove smooth illumination gradients while keeping dark LCD strokes."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32) + 1
    # Estimate the background at reduced resolution to keep the blur inexpensive.
    small = cv2.resize(gray, (64, 24), interpolation=cv2.INTER_AREA)
    background = cv2.resize(cv2.GaussianBlur(small, (0, 0), 4), gray.shape[::-1])
    corrected = np.clip(155 + 150 * np.log(gray / background), 0, 255).astype(np.uint8)
    return cv2.cvtColor(corrected, cv2.COLOR_GRAY2BGR)


def retry(crop):
    """Only corroborate readings within this exposure, never across time."""
    h, w = crop.shape[:2]
    if w < 96 or h < 32 or not 1.9 <= w/h <= 3.5:
        return None
    votes = []
    unlit = not has_backlight(crop)
    shifts = ((-2, 0), (2, 0), (0, -3), (0, 3), (-1, 0), (1, 0))
    for i, (x, y) in enumerate(shifts):
        moved = cv2.warpAffine(crop, np.float32([[1, 0, x*w/100], [0, 1, y*h/100]]),
                               (w, h), borderMode=cv2.BORDER_REPLICATE)
        text, score = predict(moved)
        if score >= .90 and text.isdigit():
            if votes and votes[0][0] != text:
                return None
            votes.append((text, score))
        if len(votes) + len(shifts) - i - 1 + int(unlit) < 3:
            return None
    method = "위치 보정"
    if unlit and len(votes) == 2:
        text, score = predict(retinex(crop))
        if score >= .90 and text == votes[0][0]:
            votes.append((text, score))
            method = "위치·조명 보정"
    if len(votes) >= 3:
        return votes[0][0], min(score for _, score in votes), method, len(votes)
    return None


def _normalize_shadow(crop, scores):
    # In shadow, require agreement between the original and two different
    # background scales on this same exposure. Never substitute an older value.
    quality = float(scores.max(axis=1).min())
    if quality < .90:
        return None
    indices = scores.argmax(axis=1)
    text = "".join(str(int(i)) for i in indices if i != 10)
    if 10 in indices[1:] or indices[0] == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    for fraction in (.26, .39):
        size = round(gray.shape[0] * fraction) | 1
        normalized = cv2.divide(gray, cv2.blur(gray, (size, size)), scale=128)
        corrected = cv2.cvtColor(normalized, cv2.COLOR_GRAY2BGR)
        adjusted = digit_images(corrected)
        if adjusted is None:
            return None
        digits, score = _check_strokes(corrected, adjusted, probabilities(adjusted), False)
        if digits != text or score < .90:
            return None
        quality = min(quality, score)
    return text, quality


def _bars(cell):
    return [_percentile(cell[max(0,y-3):y+4, x-3:x+4], .78) for x,y in PROBES]


def _check_strokes(crop, cells, scores, lit):
    green_scores = None
    digits = ""
    quality = 1.
    for index, (cell, probs) in enumerate(zip(cells, scores)):
        digit = int(probs.argmax())
        score = float(probs[digit])
        if digit == 10 and index == 0 and np.mean(cell[7:33] > .5) < .10:
            quality = min(quality, score)
            continue
        if digit == 10 or (index == 0 and digit == 0):
            return digits + "?", 0.
        # Reject confident predictions with contradictory segment evidence.
        bars = _bars(cell)
        pattern = tuple(PATTERNS)[digit]
        # During LCD refresh, partially illuminated bars can resemble an 8 or 6.
        if lit and .30 < bars[6] < .55:
            if green_scores is None:
                green_cells = digit_images(crop, green_only=True)
                if green_cells is None:
                    return digits + "?", 0.
                green_scores = probabilities(green_cells)
            if green_scores[index, digit] < MIN_SCORE:
                return digits + "?", 0.
        minimum = .19 if lit else .10
        if any((bit == "1" and level < minimum) or (bit == "0" and level > .80)
               for bit, level in zip(pattern, bars)):
            return digits + "?", 0.
        # The bezel can darken top/bottom bars, so use interior strokes here.
        if not lit and score < .97 and any(pattern[i] == "0" and bars[i] > .30
                                           for i in (1, 2, 4, 5, 6)):
            return digits + "?", 0.
        clear = lit and all(level >= .65 if bit == "1" else level <= .20
                            for bit, level in zip(pattern, bars))
        if score < .85 and not clear:
            return digits + "?", 0.
        quality = min(quality, score)
        digits += str(digit)
    return digits, quality
