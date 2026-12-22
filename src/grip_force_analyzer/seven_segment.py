"""Locate a lit or unlit LCD in a camera frame and decode dark segments."""

import cv2
import numpy as np


class LcdTracker:
    """Short optical-flow fallback anchored to a detected bezel, never a reading."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.anchor = None
        self.misses = 0

    def remember(self, frame, outline, crop):
        self.reset()
        if len(outline) != 4:
            return
        points = np.float32(outline)
        # minAreaRect and contour corners use different starting vertices.
        u = points.sum(axis=1)
        v = points[:, 0] - points[:, 1]
        corners = points[[u.argmin(), v.argmax(), u.argmax(), v.argmin()]]
        if not cv2.isContourConvex(corners):
            return
        self.anchor = (cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), corners, crop.shape[:2])

    def locate(self, frame):
        if self.anchor is None or self.misses >= 3:
            self.reset()
            return None
        self.misses += 1
        previous, corners, (h, w) = self.anchor
        if previous.shape != frame.shape[:2]:
            self.reset()
            return None
        current = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        mask = np.zeros_like(previous)
        cv2.polylines(mask, [np.int32(corners)], True, 255, max(12, h//3))
        src = cv2.goodFeaturesToTrack(previous, 48, .01, 6, mask=mask)
        if src is None or len(src) < 6:
            return None
        dst, ok, error = cv2.calcOpticalFlowPyrLK(previous, current, src, None)
        back, valid, _ = cv2.calcOpticalFlowPyrLK(current, previous, dst, None)
        keep = ((ok & valid).ravel().astype(bool) & (error.ravel() < 20)
                & (np.linalg.norm((src-back).reshape(-1, 2), axis=1) < 1.5))
        if keep.sum() < 6:
            return None
        matrix, inliers = cv2.estimateAffinePartial2D(src[keep], dst[keep], ransacReprojThreshold=2)
        if matrix is None or inliers.sum() < max(6, .7*keep.sum()):
            return None
        if not .85 < np.linalg.norm(matrix[:, 0]) < 1.15:
            return None
        target = cv2.transform(corners[None], matrix)[0]
        x, y, width, height = cv2.boundingRect(target)
        if x < 0 or y < 0 or x+width > current.shape[1] or y+height > current.shape[0]:
            return None
        dest = np.float32([[0, 0], [w-1, 0], [w-1, h-1], [0, h-1]])
        crop = cv2.warpPerspective(frame, cv2.getPerspectiveTransform(target, dest), (w, h))
        return crop, (x, y, width, height), target.tolist()


def find_lcd(frame, previous=None, *, outline=None):
    """Return crop and search bounds. Optionally collect the four source corners."""
    if outline is not None:
        outline.clear()
    if previous is not None:
        x, y, width, height = previous
        left, top = max(0, x-width//2), max(0, y-height)
        search = frame[top:y+2*height, left:x+width*3//2]
        if search.size:
            local = []
            crop, box = _rectify(search, _locate(search), local)
            if box is not None:
                u, v, w, h = box
                if (0 < u and 0 < v and u+w < search.shape[1] and v+h < search.shape[0]
                        and .6*width < w < 1.5*width and .6*height < h < 1.5*height):
                    if outline is not None:
                        outline.extend((x+left, y+top) for x, y in local)
                    return crop, (left+u, top+v, w, h)
    return _rectify(frame, _locate(frame), outline)


def find_portrait_lcd(frame, *, outline=None):
    """Separate a dark bezel touching the black side bars of a phone feed."""
    if outline is not None:
        outline.clear()
    active = np.flatnonzero(frame[::16].max(axis=(0, 2)) > 12)
    if not active.size:
        return None, None
    left, right = int(active[0]), int(active[-1]) + 1
    pad = 12
    if min(left, frame.shape[1] - right) < pad or right - left < 96:
        return None, None
    content = frame[:, left:right]
    level = int(np.percentile(content[::8, ::8], 75))
    if level < 40:
        return None, None
    search = cv2.copyMakeBorder(content, 0, 0, pad, pad, cv2.BORDER_CONSTANT,
                                value=(level,)*3)
    best = _locate(search)
    if best is None:
        return None, None
    x, y, w, h = best[4]
    if w < 96 or h < 32 or x < pad-2 or x+w > search.shape[1]-pad+2:
        return None, None
    # Only the contour search sees padding. Read pixels from the original.
    raw = frame[:, left-pad:right+pad]
    local = []
    crop, _ = _rectify(raw, best, local)
    if outline is not None:
        outline.extend((u+left-pad, v) for u, v in local)
    return crop, (x+left-pad, y, w, h)


def _locate(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (38, 42, 135), (105, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = _display_rectangle(contours)
    if best is None:
        # The backlight times out while the peak reading is still visible.
        gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        _, dark = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        edges = cv2.Canny(gray, 30, 90)
        edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        candidates = []
        local = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                      cv2.THRESH_BINARY_INV, 51, 5)
        for layer in (dark, edges, local):
            outlines, _ = cv2.findContours(layer, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            candidates.extend(outlines)
        best = _display_rectangle(candidates, gray)
    return best


def _rectify(frame, best, outline=None):
    if best is None:
        return None, None
    center, w, h, angle, box, contour = best
    matrix = cv2.getRotationMatrix2D(center, angle, 1)
    matrix[:, 2] += (w / 2 - center[0], h / 2 - center[1])
    corners = cv2.approxPolyDP(contour, .025 * cv2.arcLength(contour, True), True)
    if len(corners) == 4 and cv2.isContourConvex(corners):
        # Order corners in the level coordinate system before rectifying tilt.
        points = corners.reshape(4, 2).astype(np.float32)
        level = cv2.transform(points[None], matrix)[0]
        target = np.float32([[0, 0], [round(w)-1, 0], [round(w)-1, round(h)-1], [0, round(h)-1]])
        distances = np.linalg.norm((target[:, None] - level) / (w, h), axis=2)
        if distances.min(axis=1).max() < .20:
            source = points[distances.argmin(axis=1)]
            if outline is not None:
                outline.extend(source.tolist())
            transform = cv2.getPerspectiveTransform(source, target)
            return cv2.warpPerspective(frame, transform, (round(w), round(h))), box
    if outline is not None:
        outline.extend(cv2.boxPoints((center, (w, h), angle)).tolist())
    return cv2.warpAffine(frame, matrix, (round(w), round(h))), box


def _display_rectangle(contours, gray=None):
    best = None
    best_score = 0
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < 300:
            continue
        center, (w, h), angle = cv2.minAreaRect(contour)
        if h > w:
            w, h, angle = h, w, angle - 90
        angle = (angle + 90) % 180 - 90
        if h < 12 or not 1.45 <= w / h <= 5 or abs(angle) > 40:
            continue
        fill = area / (w * h)
        if fill < 0.65:
            continue
        if gray is None and (fill < .76 or not 1.85 <= w/h <= 3.8):
            continue
        if gray is not None:
            if fill < .82 or not 2.0 <= w / h <= 3.5:
                continue
            # Check for a lighter bezel just outside the long edges.
            corners = cv2.boxPoints((center, (w, h), angle))
            transform = cv2.getPerspectiveTransform(
                corners, np.float32([[0, 35], [0, 4], [79, 4], [79, 35]])
            )
            sample = cv2.warpPerspective(gray, transform, (80, 40))
            inside = sample[6:34, 4:76]
            # Compare each rim to its own side of the LCD under uneven light.
            differences = (
                np.median(sample[1:4, 6:74]) - np.median(inside[:6]),
                np.median(sample[36:39, 6:74]) - np.median(inside[-6:]),
            )
            if max(differences) < 10 or sum(differences) < 12 or inside.std() < 4:
                continue
        score = area * fill / (1 + abs(w / h - 2.6))
        if score > best_score:
            best_score = score
            best = center, w, h, angle, cv2.boundingRect(contour), contour
    return best


# Top, upper right, lower right, bottom, lower left, upper left, middle.
PATTERNS = dict(zip((
    "1111110", "0110000", "1101101", "1111001", "0110011",
    "1011011", "1011111", "1110000", "1111111", "1111011",
), "0123456789"))


def _digit(mask):
    h, w = mask.shape
    if w < 0.29 * h:
        return ("1", 0.85) if np.mean(mask.any(axis=1)) > 0.75 else ("?", 0)
    if w > 0.95 * h:
        return "?", 0
    samples = []
    for x, y in ((.5, .08), (.86, .25), (.86, .75), (.5, .92),
                 (.14, .75), (.14, .25), (.5, .5)):
        dx, dy = (.17, .08) if x == .5 else (.14, .11)
        patch = mask[round((y-dy)*h):round((y+dy)*h),
                     round((x-dx)*w):round((x+dx)*w)]
        samples.append(np.count_nonzero(patch) / max(1, patch.size))
    key = "".join("1" if p >= .30 else "0" for p in samples)
    # Margin from the on/off threshold, not a calibrated probability.
    quality = np.mean([min(1, abs(p - .30) / .30) for p in samples])
    return PATTERNS.get(key, "?"), float(quality)


def has_backlight(color):
    _, green, red, _ = cv2.mean(color)
    return green > red + 25 and green > 130


def lcd_mask(color, threshold=0):
    # The blue channel separates green segments from the cyan backlight.
    lit = has_backlight(color)
    channel = color[:, :, 0] if lit else cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
    h, w = channel.shape
    channel = channel[round(.025*h):round(.975*h), round(.035*w):round(.965*w)]
    h, w = channel.shape
    channel = cv2.GaussianBlur(channel, (3, 3), 0)
    if lit:
        mode = cv2.THRESH_BINARY_INV if threshold else cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
        _, mask = cv2.threshold(channel, threshold, 255, mode)
    else:
        # Remove uneven illumination before thresholding dark LCD strokes.
        size = 2 * round(.13*h) + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        strokes = cv2.morphologyEx(channel, cv2.MORPH_BLACKHAT, kernel)
        # Keep bright bezel reflections out of the automatic threshold.
        interior = strokes[h//9:-h//9, w//10:-w//10]
        level, _ = cv2.threshold(interior, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        level = min(level, .55 * np.percentile(interior, 95))
        _, mask = cv2.threshold(strokes, threshold or max(7, level), 255, cv2.THRESH_BINARY)
    if np.ptp(channel) < 15:
        mask.fill(0)
    return mask


def _slot_digit(cell):
    """Measure stroke continuity inside fixed slots, including missing bars."""
    h, w = cell.shape

    def strength(x0, x1, y0, y1, horizontal=False):
        patch = cell[round(y0*h):round(y1*h), round(x0*w):round(x1*w)]
        if not horizontal:
            patch = patch.T
        # A stroke should extend across most of the probe for several rows.
        coverage = np.mean(patch > 0, axis=1)
        n = max(1, round(.18 * len(coverage)))
        return float(np.sort(coverage)[-n:].mean())

    top = strength(.32, .68, .01, .21, True)
    upper_right = strength(.57, .99, .19, .39)
    lower_right = strength(.51, .97, .61, .81)
    bottom = strength(.28, .64, .80, .99, True)
    lower_left = strength(.01, .43, .61, .81)
    upper_left = strength(.03, .49, .19, .39)
    middle = strength(.32, .68, .39, .60, True)
    levels = np.array([top, upper_right, lower_right, bottom,
                       lower_left, upper_left, middle])
    key = "".join("1" if p >= .5 else "0" for p in levels)
    digit = PATTERNS.get(key, "?")
    # Do not let six clear segments conceal an ambiguous deciding stroke.
    if digit in ("1", "7") and .25 < top < .75:
        return "?", 0.
    if digit in ("5", "9") and .25 < upper_right < .75:
        return "?", 0.
    return digit, float(np.mean(abs(levels - .5) * 2))


def dyno_cells(mask):
    """Use identical slot boundaries for registration and recognition."""
    w = mask.shape[1]
    mask = mask.copy()
    # Rim streaks extend across slots. A single horizontal bar cannot.
    rim = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, max(3, w//4)), np.uint8))
    mask[rim > 0] = 0
    return tuple(mask[:, round((c-.095)*w):round((c+.095)*w)].copy()
                 for c in (.17, .38, .59, .79))


def dyno_digits(mask, cells=None):
    h = mask.shape[0]
    digits = ""
    scores = []
    # A bezel can span the whole empty tens slot. Only vertical strokes
    # away from the top, middle and bottom bars establish digit presence.
    for index, cell in enumerate(cells if cells is not None else dyno_cells(mask)):
        upper = cell[round(.17*h):round(.38*h)]
        lower = cell[round(.62*h):round(.83*h)]
        vertical = np.vstack((upper, lower))
        columns = np.flatnonzero(np.count_nonzero(vertical, axis=0) > .10*h)
        if not columns.size:
            if index == 0 and np.mean(vertical > 0) < .025:
                continue
            return digits + "?", 0.
        digit, score = _slot_digit(cell)
        if digit == "?" or (index == 0 and digit == "0"):
            return digits + "?", 0.
        digits += digit
        scores.append(score)
    return digits, min(scores)


def decode_lcd(color, threshold=0):
    mask = lcd_mask(color, threshold)
    h, w = mask.shape

    # Separate the small baseline dot before joining broken segment strokes.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    dots = []
    for i, (x, y, width, height, area) in enumerate(stats[1:], 1):
        if max(width, height) < .14*h:
            if y > .65*h and .4 < width/height < 2 and area >= .001*h*h:
                dots.append(x + width/2)
            mask[labels == i] = 0
        elif width > h or (x == 0 or x + width == w) and width < .1*h:
            mask[labels == i] = 0

    # Slanted digits can overlap in projection. Use the vertical strokes to
    # estimate their lean, then straighten the row before splitting digits.
    strokes = cv2.HoughLinesP(mask, 1, np.pi / 180, max(6, round(.15*h)),
                              minLineLength=.2*h, maxLineGap=.04*h)
    if strokes is not None:
        # OpenCV can return (N, 4) or (N, 1, 4). Keep all four endpoints.
        lines = np.asarray(strokes).reshape(-1, 4)
        slopes = [(x2-x1)/(y2-y1) for x1,y1,x2,y2 in lines
                  if abs(y2-y1) >= .2*h and abs(x2-x1) < .22*abs(y2-y1)]
        if len(slopes) >= 3:
            slope = float(np.median(slopes))
            transform = np.float32([[1, -slope, slope*h/2], [0, 1, 0]])
            mask = cv2.warpAffine(mask, transform, (w, h), flags=cv2.INTER_NEAREST)
            dots = [x - slope*.4*h for x in dots]
    columns = (np.count_nonzero(mask, axis=0) > .045*h).astype(np.uint8)
    gap = max(1, round(.018*h))
    columns = cv2.morphologyEx(columns[None, :], cv2.MORPH_CLOSE,
                               np.ones((1, 2*(gap//2)+1), np.uint8))[0]
    edges = np.flatnonzero(np.diff(np.pad(columns, 1)))
    digits = []
    for left, right in edges.reshape(-1, 2):
        part = mask[:, left:right]
        rows = np.flatnonzero(part.any(axis=1))
        if not rows.size or rows[-1] - rows[0] < .45*h:
            continue
        digit, score = _digit(part[rows[0]:rows[-1]+1])
        digits.append((left, right, digit, score))
    if not 1 <= len(digits) <= 5:
        return "", 0, mask
    text = ""
    for i, (left, right, digit, score) in enumerate(digits):
        if i:
            points = [x for x in dots if digits[i-1][1] - .04*h <= x < left + .04*h]
            if points:
                if len(points) > 1 or "." in text:
                    return text + "?", 0, mask
                text += "."
        text += digit
    return text, min(d[3] for d in digits), mask
