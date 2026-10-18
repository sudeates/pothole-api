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
# Model 640 pikselde eğitildi ve girdiyi zaten 640'a küçültüyor; daha büyüğünü bellekte tutmak boşa.
# 2 kat pay, küçültme kalitesi için.
MAX_SIDE = 2 * 640
# Aynı anda en fazla bu kadar resim açılır. JPEG küçük açılıyor ama PNG/WebP tam boyutta açılmak
# zorunda; 59 MP bir PNG ~180 MB tutar, bu sınır olmadan eşzamanlı istekler konteyneri öldürür.
decode_slots = threading.BoundedSemaphore(2)
EXIF_ORIENTATION = 0x0112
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
    logger.warning("%s rejected (%d): %s", filename, status_code, detail)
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
        reject(413, "File is larger than 10 MB", file.filename)

    with decode_slots:
        try:
            img = Image.open(io.BytesIO(data))
            # Boyut başlıktan okunur; pikseller belleğe alınmadan önce kontrol edilir.
            if img.width * img.height > MAX_PIXELS:
                reject(400, "Image has too many pixels (limit 60 MP)", file.filename)
            # Kutular kullanıcının gördüğü (EXIF'e göre döndürülmüş) resmin koordinatlarında dönmeli.
            if img.getexif().get(EXIF_ORIENTATION, 1) in (5, 6, 7, 8):  # 90/270 derece: en-boy yer değiştirir
                orig_w, orig_h = img.height, img.width
            else:
                orig_w, orig_h = img.width, img.height
            # JPEG'i doğrudan 1/2, 1/4 veya 1/8 boyutta açar; diğer formatlarda etkisizdir.
            img.draft("RGB", (MAX_SIDE, MAX_SIDE))
            img.load()  # Image.open tembeldir; bozuk resim burada yakalanır
        except UnidentifiedImageError:
            reject(400, "File is not an image", file.filename)
        except Image.DecompressionBombError:
            reject(400, "Image has too many pixels (limit 60 MP)", file.filename)
        except OSError:
            reject(400, "Image is corrupt or truncated", file.filename)
        # Paletli/siyah-beyaz resimler küçültülürken en yakın komşuya düşer; önce renkliye çevir.
        if img.mode in ("P", "1"):
            img = img.convert("RGB")
        # Önce küçült: döndürme ve renk çevirme tam boyutlu resmin kopyalarını üretir.
        img.thumbnail((MAX_SIDE, MAX_SIDE))  # en-boy oranını korur, küçükse dokunmaz
        img = ImageOps.exif_transpose(img).convert("RGB")

    with model_lock:
        results = model(img, conf=0.25)
    boxes = results[0].boxes

    # Model küçültülmüş resmi gördü; kutuları orijinal ölçeğe geri taşı.
    sx, sy = orig_w / img.width, orig_h / img.height
    detections = []
    for box in boxes:
        x1, y1, x2, y2 = box.xyxy[0].tolist()
        detections.append({
            "box": [round(x1 * sx), round(y1 * sy), round(x2 * sx), round(y2 * sy)],
            "confidence": round(float(box.conf[0]), 3),
            "class": model.names[int(box.cls[0])],
        })

    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s | %d bytes | %dx%d (model %dx%d) | %d potholes | %.0f ms",
        file.filename, len(data), orig_w, orig_h, img.width, img.height, len(detections), elapsed_ms,
    )
    return {"count": len(detections), "detections": detections}
