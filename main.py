import io
import logging
import os
import threading
import time

from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from ultralytics import YOLO

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("pothole-api")

MAX_FILE_SIZE = 10 * 1024 * 1024  # bayt
MAX_PIXELS = 60_000_000  # 60 MP; telefon fotoğrafları rahat sığar
# Docker'da env'den gelir; yerelde ayarlanmamışsa eğitim reposundaki baseline kullanılır.
MODEL_PATH = os.environ.get(
    "MODEL_PATH",
    r"C:\Staj projeleri\pothole_detection\runs\reviewed-v1-baseline_20260915_223719_077806\weights\best.pt",
)

app = FastAPI(title="Pothole API")

# Model uygulama açılırken bir kere yüklenir; her istekte yeniden yüklenmez.
model = YOLO(MODEL_PATH)
# Aynı model nesnesi thread'ler arasında güvenli değil; çağrıları sıraya sokar.
model_lock = threading.Lock()


def reject(status_code, detail, filename):
    logger.warning("%s reddedildi (%d): %s", filename, status_code, detail)
    raise HTTPException(status_code=status_code, detail=detail)


@app.get("/health")
def health():
    return {"status": "ok"}


# async yerine def: FastAPI def endpoint'ini thread havuzunda çalıştırır,
# böylece model çalışırken sunucu diğer isteklere cevap verebilir.
@app.post("/detect")
def detect(file: UploadFile = File(...)):
    start = time.perf_counter()
    data = file.file.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        reject(413, "Dosya 10 MB'den büyük", file.filename)

    try:
        img = Image.open(io.BytesIO(data))
        # Boyut başlıktan okunur; pikseller belleğe alınmadan önce kontrol edilir.
        if img.width * img.height > MAX_PIXELS:
            reject(400, "Resmin piksel boyutu çok büyük", file.filename)
        img.load()  # Image.open tembeldir; bozuk resim burada yakalanır
    except UnidentifiedImageError:
        reject(400, "Dosya bir resim değil", file.filename)
    except Image.DecompressionBombError:
        reject(400, "Resmin piksel boyutu çok büyük", file.filename)
    except OSError:
        reject(400, "Resim bozuk veya eksik", file.filename)
    img = ImageOps.exif_transpose(img).convert("RGB")

    with model_lock:
        results = model(img, conf=0.25)
    boxes = results[0].boxes

    detections = []
    for box in boxes:
        x1, y1, x2, y2 = box.xyxy[0].tolist()
        detections.append({
            "box": [round(x1), round(y1), round(x2), round(y2)],
            "confidence": round(float(box.conf[0]), 3),
            "class": model.names[int(box.cls[0])],
        })

    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s | %d bayt | %dx%d | %d çukur | %.0f ms",
        file.filename, len(data), img.width, img.height, len(detections), elapsed_ms,
    )
    return {"count": len(detections), "detections": detections}
