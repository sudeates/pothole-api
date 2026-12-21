"""Measure the pothole model on images it never saw in training (RDD2022 India).

A prediction counts as correct when its box overlaps a labelled pothole (D40) box
by IoU >= 0.5; each labelled box can be matched only once. Images with no D40 box
(clean road or cracks only) test false alarms.

Usage (from the repo root):
    venv\\Scripts\\python eval\\evaluate.py --pos 300 --neg 200
"""
import argparse
import glob
import json
import os
import random
import time
import xml.etree.ElementTree as ET

from ultralytics import YOLO

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "eval", "data", "India", "India", "train")
THRESHOLDS = [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7]


def load_labels(xml_path):
    root = ET.parse(xml_path).getroot()
    boxes = []
    for obj in root.iter("object"):
        if obj.findtext("name") != "D40":
            continue
        b = obj.find("bndbox")
        boxes.append([float(b.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax")])
    return boxes


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def match(preds, gts, thr):
    """Return (true positives, false positives) for predictions at or above thr."""
    used = set()
    tp = fp = 0
    for p in sorted((p for p in preds if p["conf"] >= thr), key=lambda p: -p["conf"]):
        best, best_j = 0.0, None
        for j, g in enumerate(gts):
            if j not in used:
                v = iou(p["box"], g)
                if v > best:
                    best, best_j = v, j
        if best >= 0.5:
            used.add(best_j)
            tp += 1
        else:
            fp += 1
    return tp, fp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pos", type=int, default=300, help="images with potholes")
    ap.add_argument("--neg", type=int, default=200, help="images without potholes")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--model", default=os.path.join(ROOT, "models", "best.pt"))
    ap.add_argument("--split", help="evaluate every image of this split from yolo_india/splits.json (ignores --pos/--neg)")
    ap.add_argument("--tag", default="", help="suffix for the result file name")
    ap.add_argument("--country", default="India", help="RDD2022 country folder under eval/data (e.g. Japan)")
    args = ap.parse_args()
    global DATA
    DATA = os.path.join(ROOT, "eval", "data", args.country, args.country, "train")

    items = []
    for x in sorted(glob.glob(os.path.join(DATA, "annotations", "xmls", "*.xml"))):
        name = os.path.splitext(os.path.basename(x))[0]
        items.append((name, load_labels(x)))
    if args.split:
        with open(os.path.join(ROOT, "eval", "data", "yolo_india", "splits.json")) as f:
            keep = set(json.load(f)[args.split])
        sample = [i for i in items if i[0] in keep]
        args.pos = sum(1 for i in sample if i[1])
        args.neg = len(sample) - args.pos
    else:
        pos = [i for i in items if i[1]]
        neg = [i for i in items if not i[1]]
        rng = random.Random(args.seed)
        sample = rng.sample(pos, min(args.pos, len(pos))) + rng.sample(neg, min(args.neg, len(neg)))

    model = YOLO(args.model)
    records = []
    t0 = time.time()
    for k, (name, gts) in enumerate(sample, 1):
        img = os.path.join(DATA, "images", name + ".jpg")
        r = model(img, conf=0.01, verbose=False)[0]
        preds = [{"box": b.xyxy[0].tolist(), "conf": float(b.conf[0])} for b in r.boxes]
        records.append({"image": name, "gts": gts, "preds": preds})
        if k % 100 == 0:
            print(f"{k}/{len(sample)} images, {time.time() - t0:.0f} s", flush=True)

    n_gt = sum(len(r["gts"]) for r in records)
    print(f"\n{len(sample)} images ({args.pos} with potholes, {args.neg} without), {n_gt} labelled potholes")
    print("conf  precision  recall   F1    | neg images with a false alarm")
    summary = []
    for thr in THRESHOLDS:
        tp = fp = 0
        neg_alarm = 0
        for r in records:
            a, b = match(r["preds"], r["gts"], thr)
            tp += a
            fp += b
            if not r["gts"] and any(p["conf"] >= thr for p in r["preds"]):
                neg_alarm += 1
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / n_gt if n_gt else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        n_neg = sum(1 for r in records if not r["gts"])
        summary.append({"conf": thr, "precision": prec, "recall": rec, "f1": f1,
                        "neg_false_alarm_rate": neg_alarm / n_neg if n_neg else 0.0})
        mark = "  <- API default" if thr == 0.25 else ""
        print(f"{thr:4.2f}   {prec:6.3f}   {rec:6.3f}  {f1:6.3f}  | {neg_alarm}/{n_neg}{mark}")

    out = os.path.join(ROOT, "eval", "results")
    os.makedirs(out, exist_ok=True)
    c = args.country.lower()
    tag = f"{c}_{args.split}" if args.split else f"{c}_pos{args.pos}_neg{args.neg}_seed{args.seed}"
    if args.tag:
        tag += "_" + args.tag
    with open(os.path.join(out, tag + ".json"), "w", encoding="utf-8") as f:
        json.dump({"args": vars(args), "summary": summary, "records": records}, f)
    print(f"\nsaved eval/results/{tag}.json")


if __name__ == "__main__":
    main()
