# Pothole API

A FastAPI service that detects potholes in road images with a YOLOv8n model and runs in a
CPU-only Docker container.

You upload a photo and get back the bounding boxes in the coordinates of the original image.
The model was trained and evaluated in a separate repo,
[pothole-detection](https://github.com/sudeates/pothole-detection) (val mAP50 0.716, test
0.715). This repo is about serving that model safely.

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

Interactive docs are at `http://localhost:8000/docs`.

| Status | When |
|---|---|
| 200 | Image processed (zero detections is still 200) |
| 400 | Not an image, empty, truncated/corrupt, or over 60 megapixels |
| 413 | File larger than 10 MB |

Errors come back as `{"detail": "File is not an image"}`.

## Run with Docker

The model weights are not in this repo. They are published as a
[GitHub Release](https://github.com/sudeates/pothole-detection/releases/tag/model-v1.0) of the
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

## Run locally

```bash
python -m venv venv
venv\Scripts\activate          # Windows; on Linux/macOS: source venv/bin/activate
pip install torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt

python fetch_model.py          # downloads models/best.pt and verifies it
uvicorn main:app --reload
```

torch is not in `requirements.txt` on purpose. Docker installs the CPU wheel, while a local
machine with a GPU can install the CUDA build instead.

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
2. A semaphore allows at most 2 images to be decoded at the same time. PNG and WebP cannot be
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

## Tests

```bash
pytest -q
```

16 tests cover the happy path, API output vs. the model called directly, non-image, empty,
truncated and oversized inputs, decompression bombs, EXIF rotation (including non-square
portrait phone photos), and box scaling for large JPEGs and PNGs.

Run `bash bench/bellek_testi.sh` (Git Bash or Linux, needs the built `pothole-api` image)
after changing image decoding in `main.py` or `MALLOC_ARENA_MAX`. Unit tests do not measure
memory.

**Known limitation:** the tests read their sample image from an absolute Windows path in the
training repo (`SAMPLE` in `test_main.py`). Change it to run the tests on another machine.

## Roadmap

- [x] Ship the model weights outside git (GitHub Release + SHA256 pin) so a clean clone builds
- [ ] Deploy to Google Cloud Run (`--memory 2Gi`, limited concurrency, auth and rate limiting)
- [ ] CI with GitHub Actions: tests, `pip-audit`, image build
- [ ] Damage description for each detected pothole with a vision-language model

## Project structure

```
main.py               FastAPI app: /health, /detect
fetch_model.py        downloads and verifies the model weights
test_main.py          pytest suite
Dockerfile            CPU inference image
bench/bellek_testi.sh memory ceiling benchmark
.claude/agents/       review agents used during development
```
