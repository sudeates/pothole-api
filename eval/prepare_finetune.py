"""Split RDD2022 India into train / val / test and write YOLO labels for fine-tuning.

The test images are never used for training, so the before/after comparison is fair.
Only D40 (pothole) boxes become labels; images without D40 get an empty label file
and teach the model what a pothole-free road looks like.

Usage (from the repo root):
    python eval/prepare_finetune.py
"""
import glob
import json
import os
import random
import shutil
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "eval", "data", "India", "India", "train")
OUT = os.path.join(ROOT, "eval", "data", "yolo_india")
SEED = 0
TEST_FRAC = 0.2
VAL_FRAC = 0.1


def yolo_lines(xml_path):
    root = ET.parse(xml_path).getroot()
    w = float(root.find("size").findtext("width"))
    h = float(root.find("size").findtext("height"))
    lines = []
    for obj in root.iter("object"):
        if obj.findtext("name") != "D40":
            continue
        b = obj.find("bndbox")
        x1, y1, x2, y2 = (float(b.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax"))
        lines.append(f"0 {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
    return lines


def main():
    names = sorted(os.path.splitext(os.path.basename(p))[0]
                   for p in glob.glob(os.path.join(SRC, "annotations", "xmls", "*.xml")))
    rng = random.Random(SEED)
    rng.shuffle(names)
    n_test = int(len(names) * TEST_FRAC)
    n_val = int(len(names) * VAL_FRAC)
    splits = {"test": names[:n_test], "val": names[n_test:n_test + n_val], "train": names[n_test + n_val:]}

    for split, items in splits.items():
        img_dir = os.path.join(OUT, split, "images")
        lbl_dir = os.path.join(OUT, split, "labels")
        os.makedirs(img_dir, exist_ok=True)
        os.makedirs(lbl_dir, exist_ok=True)
        for n in items:
            shutil.copy2(os.path.join(SRC, "images", n + ".jpg"), os.path.join(img_dir, n + ".jpg"))
            lines = yolo_lines(os.path.join(SRC, "annotations", "xmls", n + ".xml"))
            with open(os.path.join(lbl_dir, n + ".txt"), "w") as f:
                f.write("\n".join(lines))
        print(split, len(items))

    with open(os.path.join(OUT, "splits.json"), "w") as f:
        json.dump(splits, f)
    with open(os.path.join(OUT, "data.yaml"), "w") as f:
        f.write(f"path: {OUT}\ntrain: train/images\nval: val/images\ntest: test/images\nnames:\n  0: pothole\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
