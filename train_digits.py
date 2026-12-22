"""Train on labeled sessions only. Pass a separate session to --evaluate."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from grip_force_analyzer.dataset import load_samples
from grip_force_analyzer.digit_cnn import digit_images, MODEL, MIN_SCORE, predict, PROBES, weights
from grip_force_analyzer.seven_segment import PATTERNS
from grip_force_analyzer.templates import slot_labels


def read(path):
    return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def examples(folder):
    rows, labels = load_samples(folder)
    for row in rows:
        answer = labels.get(row["image"])
        if answer and answer != "skip":
            crop = read(folder / row["lcd"]) if row["lcd"] else None
            yield row, crop, answer


def synthetic(digit, rng):
    cell = np.zeros((40, 20), np.float32)
    if digit != 10:
        for i, ((x,y), on) in enumerate(zip(PROBES, tuple(PATTERNS)[digit])):
            dx, dy = (5, 0) if i in (0, 3, 6) else (0, 6)
            intensity = rng.uniform(.55, 1.) if on == "1" else rng.uniform(0, .19)
            cv2.line(cell, (x-dx,y-dy), (x+dx,y+dy), intensity, int(rng.integers(2, 5)))
    return cell


def train(folders, templates):
    import torch
    from torch import nn
    torch.set_num_threads(2)
    torch.manual_seed(42)
    rng = np.random.default_rng(42)
    groups = defaultdict(list)

    def add(crop, answer):
        cells = digit_images(crop) if crop is not None else None
        if cells is None:
            return
        for digit, cell in zip(slot_labels(answer), cells):
            density = (cell > .5).mean()
            if digit == " " and density < .06:
                groups[10].append(cell)
            elif digit != " " and .06 < density < .65:
                groups[int(digit)].append(cell)

    for folder in folders:
        for row, crop, answer in examples(folder):
            if row.get("review_status", "candidate") == "candidate":
                add(crop, answer)
    if templates:
        for path in templates.glob("*/[0-9]*/lcd.png"):
            if not (path.parent / "excluded").exists():
                digits = path.parent.name.split("_")[-1]
                add(read(path), digits[:-2] + "." + digits[-2:])
    print("Training cells (10 = blank)", {k:len(v) for k,v in groups.items()})
    inputs, labels = [], []
    for digit in range(11):
        refs = groups[digit]
        for _ in range(300):
            if refs and rng.random() < min(.5, len(refs)/30):
                cell = refs[rng.integers(len(refs))]
            else:
                cell = synthetic(digit, rng)
            lean = rng.uniform(-.11, .06)
            matrix = np.float32([[1, lean, rng.uniform(-2,2)-20*lean],
                                 [0, 1, rng.uniform(-1.5,1.5)]])
            cell = cv2.warpAffine(cell, matrix, (20, 40))
            cell = cv2.GaussianBlur(cell, (5,5), rng.uniform(.25,1.2))
            inputs.append(np.clip(cell + rng.normal(0, .07, cell.shape), 0, 1))
            labels.append(digit)
    x = torch.tensor(np.array(inputs), dtype=torch.float32)[:,None]
    y = torch.tensor(labels)
    net = nn.Sequential(nn.Conv2d(1, 12, 5, 2, 2), nn.ReLU(), nn.MaxPool2d(2),
                        nn.Flatten(), nn.Linear(600, 11))
    opt = torch.optim.Adam(net.parameters(), lr=.006)
    for _ in range(16):
        for idx in torch.randperm(len(y)).split(128):
            loss = nn.functional.cross_entropy(net(x[idx]), y[idx])
            opt.zero_grad()
            loss.backward()
            opt.step()
    tmp = MODEL.with_suffix(".tmp.npz")
    np.savez(tmp, **{str(i):p.detach().numpy() for i,p in enumerate(net.parameters())})
    tmp.replace(MODEL)
    weights.cache_clear()


def evaluate(folder):
    counts = Counter()
    for row, crop, answer in examples(folder):
        digits, score = predict(crop) if crop is not None else ("?", 0.)
        value = int(digits)/100 if digits.isdigit() and score >= MIN_SCORE else None
        old = float(row["value"]) if row["value"] else None
        for method, result in (("recorded", old), ("CNN", value)):
            outcome = "missing" if result is None else "correct" if result == float(answer) else "wrong"
            counts[method, outcome] += 1
        if value != float(answer):
            print(row["image"], answer, digits, round(score, 3))
    print(folder, counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sessions", nargs="*", type=Path)
    parser.add_argument("--templates", type=Path)
    parser.add_argument("--evaluate", type=Path)
    args = parser.parse_args()
    if args.evaluate and args.evaluate.resolve() in [p.resolve() for p in args.sessions]:
        parser.error("Use a separate session for evaluation.")
    if args.sessions:
        train(args.sessions, args.templates)
    if args.evaluate:
        evaluate(args.evaluate)
