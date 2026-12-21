# Pothole API

**Live demo: https://pothole-api-8tsu.onrender.com/** (free tier: the first request after idle
takes about a minute while the server wakes up)

Upload a road photo. A YOLOv8n detector marks the potholes, then a vision-language model
(Gemini) reads the same photo and writes a work order: what it sees, a severity from 1 to 5,
the damage types and one action for the maintenance crew.

![Pothole inspection page](docs/screenshot.png)

The detector was trained and evaluated in a separate repo,
[pothole-detection](https://github.com/sudeates/pothole-detection) (val mAP50 0.716, test
0.715). This repo is about serving it: bounded memory, safe input handling, a report that
degrades instead of failing, CI, and a deploy that fits in 512 MB.

## How it works

```
photo -> validate + decode small -> YOLOv8n (CPU) -> boxes
                                          |
                     boxes found? -> Gemini (image + boxes, fixed JSON schema) -> report
                                          |
                     Gemini fails? -> boxes still returned, report_error says why
```

## API

### `GET /health`

```json
{"status": "ok"}
```

### `POST /detect`

Multipart upload with a single `file` field.

```bash
curl -F "file=@road.jpg" http://localhost:8000/detect
```

```json
{
  "count": 2,
  "detections": [
    {"box": [324, 170, 427, 401], "confidence": 0.536, "class": "pothole"},
    {"box": [338, 477, 454, 640], "confidence": 0.532, "class": "pothole"}
  ]
}
```

- `box` is `[x1, y1, x2, y2]` in pixels of the image as the user sees it (after EXIF rotation).
- The confidence threshold is 0.25.

### `POST /inspect`

Same upload, plus the damage report.

```json
{
  "count": 2,
  "detections": [ ... same as /detect ... ],
  "report": {
    "summary": "Severe cracking and multiple potholes along the wheel path indicating pavement failure.",
    "severity": 4,
    "damage_types": ["longitudinal cracking", "alligator cracking", "pothole"],
    "recommended_action": "Mill and resurface the affected lane to address extensive cracking and potholes.",
    "model": "gemini-3.5-flash-lite"
  },
  "report_error": null
}
```

- The language model gets the downscaled image the detector saw and the boxes in that image's
  coordinates, and must answer in a fixed JSON schema, so there is no free-text parsing.
  Severity is clamped to 1–5.
- If no pothole is found, the language model is not called (saves the free quota) and
  `report` is `null`.
- If Gemini fails (quota, timeout, bad answer), the request still returns 200 with the boxes
  and `report_error` set. A 500/503 from Gemini is retried once; a 429 (quota) is not.
- The API key never appears in error messages (tested).

Interactive docs are at `/docs`, and `/` serves the inspection page.

| Status | When |
|---|---|
| 200 | Image processed (zero detections is still 200) |
| 400 | Not an image, empty, truncated/corrupt, or over 60 megapixels |
| 413 | File larger than 10 MB |

Errors come back as `{"detail": "File is not an image"}`.

## Run with Docker

The model weights are not in this repo. They are published as a
[GitHub Release](https://github.com/sudeates/pothole-detection/releases/tag/model-v1.1) of the
training repo, and `fetch_model.py` downloads them during the build and checks the SHA256
pinned in the script. If the file does not match, the build fails. To ship a new model, publish
a new release and change `MODEL_URL` and `MODEL_SHA256`.

```bash
docker build -t pothole-api .
docker run --rm -p 8000:8000 --memory 2g pothole-api
```

The container honors `PORT` (default 8000), so it runs on platforms like Cloud Run without
changes:

```bash
docker run --rm -p 8080:8080 -e PORT=8080 pothole-api
```

Image details:

- `python:3.11-slim` with the CPU build of PyTorch, which keeps the image at about 2 GB instead
  of several GB with CUDA.
- `opencv-python-headless`, so no GUI libraries (libGL) are needed.
- Runs as a non-root user, has a `HEALTHCHECK` on `/health`, and uvicorn is PID 1, so it
  receives `SIGTERM` directly.
- `YOLO_AUTOINSTALL=False`: Ultralytics may not `pip install` packages at runtime. Every
  dependency is pinned in `requirements.txt`.

## Deploy (Render, free tier)

`render.yaml` is a Render Blueprint, so the whole service is defined in the repo:

- Docker runtime, free plan (512 MB RAM), health check on `/health`.
- `autoDeployTrigger: checksPass`: a commit goes live only after GitHub Actions passes.
- `GEMINI_API_KEY` is entered in the Render dashboard, never committed.
- `DECODE_SLOTS=1`: one image decoded at a time to stay inside 512 MB. Four concurrent 4000x3000
  PNG uploads on the live service all returned 200 without a restart.
- `OMP_NUM_THREADS=1`: the free tier gives a small share of a CPU. With PyTorch's default
  threads, a warm `/detect` took about 40 s; single-threaded it dropped to about 20 s
  (measured on the live service, 2026-12-15). Locally the same inference takes ~50 ms, so the
  rest is the free CPU share.

Why Render: Hugging Face Docker Spaces now need a paid plan, and Cloud Run needs billing.

## Run locally

```bash
python -m venv venv
venv\Scripts\activate          # Windows; on Linux/macOS: source venv/bin/activate
pip install torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt

python fetch_model.py          # downloads models/best.pt and verifies it
echo GEMINI_API_KEY=... > .env  # optional, free key from aistudio.google.com; only /inspect needs it
uvicorn main:app --reload
```

torch is not in `requirements.txt` on purpose. Docker installs the CPU wheel, while a local
machine with a GPU can install the CUDA build instead.

## Evaluation on unseen roads

The original model was trained on MWPD (close-up pothole photos). To see how it does on real
dashcam footage, it was measured on [RDD2022](https://github.com/sekilab/RoadDamageDetector)
(CC BY-SA 4.0), where the pothole class is `D40`. A prediction counts when it overlaps a
labelled pothole by IoU >= 0.5; images without `D40` count false alarms. All numbers below use
the API's default confidence of 0.25. Scripts are in `eval/`; data and weights stay out of git.

Three models were compared:

- **Original:** the deployed model, trained on MWPD only.
- **India only:** the original fine-tuned for 30 epochs on RDD2022 India (70% train, 10% val).
- **Mixed:** the original fine-tuned for 30 epochs on MWPD + RDD2022 India together.

**RDD2022 India test split** (1,541 dashcam images never used in training, 642 potholes):

| | Original | India only | Mixed |
|---|---|---|---|
| Precision | 0.047 | 0.565 | 0.573 |
| Recall | 0.047 | 0.231 | 0.249 |
| Pothole-free images with a false alarm | 410 / 1,241 | 11 / 1,241 | 34 / 1,241 |

**MWPD validation** (249 close-up images, 545 potholes):

| | Original | India only | Mixed |
|---|---|---|---|
| Precision | 0.725 | 0.306 | 0.796 |
| Recall | 0.659 | 0.114 | 0.626 |
| mAP50 | 0.716 | 0.097 | 0.712 |

Fine-tuning on India alone made the model forget the close-up potholes it used to find
(catastrophic forgetting). Training on both datasets together kept MWPD performance and gained
the India improvement. This set was also used to pick the best epoch, so these numbers are
slightly optimistic.

**RDD2022 Japan** (no model saw any Japanese image; 1,390 images with 2,243 potholes plus
1,500 pothole-free images):

| | Original | India only | Mixed |
|---|---|---|---|
| Precision | 0.177 | 0.330 | 0.270 |
| Recall | 0.244 | 0.047 | 0.175 |
| F1 | 0.205 | 0.083 | 0.212 |
| Pothole-free images with a false alarm | 694 / 1,500 | 75 / 1,500 | 304 / 1,500 |

None of the models generalize to a third country. A visual check (`eval/results/japan_pos.jpg`,
`japan_neg.jpg`; green = label, red = model) shows the labels are correct: the Japanese potholes
are small, far away and shallow, and the mixed model draws no box on any of the 12 sampled
pothole images. The one false alarm in the pothole-free sample is a drain grate. Next steps are
training at 1024 px (small objects) with Japan added, and holding out another country (US) as
the test.

Reproduce (needs `ultralytics`; data under `eval/data/`, see the docstrings):

```bash
python eval/prepare_finetune.py                     # India -> 70/10/20 split, YOLO labels
python eval/evaluate.py --split test --tag baseline # India test split
python eval/evaluate.py --country Japan --pos 1390 --neg 1500 --model <weights>
yolo detect train model=models/best.pt data=eval/data/combined.yaml epochs=30 imgsz=640 batch=8
```

`combined.yaml` lists the MWPD and India `train`/`val` image folders together.

## Design notes

**Memory is bounded per request.** Measured with `bench/bellek_testi.sh` (cgroup
`memory.peak`, fresh container per scenario, `--memory 2g`):

| Scenario | Before | After |
|---|---|---|
| 8 concurrent 59 MP JPEGs | ~5 GB, container killed | ~0.4 GB |
| 16 concurrent 59 MP PNGs | not tested | 0.9–1.1 GB, no kill |
| Idle | ~200 MB | ~200 MB |

The model only sees 640 px input, so decoding a 59 MP photo at full size was wasted memory.
These four changes bound it:

1. JPEGs are decoded directly at 1/2, 1/4 or 1/8 scale (`Image.draft`), and every image is
   shrunk to a 1280 px long side before rotation and color conversion.
2. A semaphore allows at most 2 images (`DECODE_SLOTS`) to be decoded at the same time. PNG and WebP cannot be
   decoded small, and a 59 MP PNG holds about 180 MB in memory.
3. The pixel count is checked from the header before any pixels are loaded (60 MP limit), and
   the upload is read with a 10 MB cap.
4. `MALLOC_ARENA_MAX=2` stops glibc from keeping a separate memory pool per thread. This alone
   lowered the 8-request peak from 1.9 GB to 0.9 GB.

**Boxes come back in the original image's coordinates.** The model sees the downscaled image,
and the boxes are scaled back. EXIF orientations 5–8 swap width and height, which is handled
explicitly. Tests check that a large or rotated image returns the same boxes as the model run
directly on the original.

**Concurrency.** `/detect` is a plain `def`, so FastAPI runs it in a thread pool and `/health`
stays responsive during inference. The YOLO object is not thread-safe, so inference goes
through a lock.

## Tests and CI

```bash
pytest -q
```

29 tests. `test_main.py` covers the happy path, API output vs. the model called directly,
non-image, empty, truncated and oversized inputs, decompression bombs, EXIF rotation (including
non-square portrait phone photos), and box scaling for large JPEGs and PNGs. `test_inspect.py`
covers the report path with Gemini mocked: boxes sent to the language model stay inside the
image it receives, no call when nothing is detected, fallback when Gemini fails, retry on 503
but not on 429, severity clamping, unparseable answers, and the API key never leaking into an
error.

GitHub Actions (`.github/workflows/test.yml`) installs the same CPU stack as the image, fetches
the model, runs the tests and runs `pip-audit`. On its first run the audit found 42 known
vulnerabilities in Pillow 12.3.0, which decodes every upload here; upgrading to 13.0.0 cleared
them.

Run `bash bench/bellek_testi.sh` (Git Bash or Linux, needs the built `pothole-api` image)
after changing image decoding in `main.py` or `MALLOC_ARENA_MAX`. Unit tests do not measure
memory.

## Roadmap

- [x] Ship the model weights outside git (GitHub Release + SHA256 pin) so a clean clone builds
- [x] Damage report with a vision-language model, degrading to plain detections on failure
- [x] CI with GitHub Actions: tests and `pip-audit`
- [x] Deploy on Render free tier from a Blueprint, gated on CI
- [x] Evaluate on photos from outside the training set (RDD2022 India and Japan, see above)
- [ ] Generalize to new countries: train at 1024 px with more countries, test on a held-out one
- [ ] Compare model severity with human ratings
- [ ] ONNX export for faster CPU inference and a smaller image
- [ ] Auth and rate limiting before any real traffic

## Project structure

```
main.py               FastAPI app: /, /health, /detect, /inspect
describer.py          Gemini call: prompt, JSON schema, retry, errors
static/index.html     inspection page (no build step, no framework)
fetch_model.py        downloads and verifies the model weights
test_main.py          detection tests
test_inspect.py       report and page tests (Gemini mocked)
testdata/sample.jpg   test image
render.yaml           Render Blueprint
.github/workflows/    CI: tests + pip-audit
Dockerfile            CPU inference image
bench/bellek_testi.sh memory ceiling benchmark
eval/                 RDD2022 evaluation and fine-tune data preparation
.claude/agents/       review agents used during development
```

## Credits

The sample image (`testdata/sample.jpg`, `static/example.jpg`) and the training data come from
[Multi-Weather Pothole Detection (MWPD)](https://data.mendeley.com/datasets/s5hx9n2jc3/2) by
Shahnaj Parvin, Foysal Munsy and Kamruddin Nur, DOI 10.17632/s5hx9n2jc3.2, licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
