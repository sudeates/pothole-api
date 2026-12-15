import io
import logging
import os
import threading
import time

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from ultralytics import YOLO

import describer

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("pothole-api")

MAX_FILE_SIZE = 10 * 1024 * 1024  # bayt
MAX_PIXELS = 60_000_000  # 60 MP; telefon fotoğrafları rahat sığar
# Model 640 pikselde eğitildi ve girdiyi zaten 640'a küçültüyor; daha büyüğünü bellekte tutmak boşa.
# 2 kat pay, küçültme kalitesi için.
MAX_SIDE = 2 * 640
# Aynı anda en fazla bu kadar resim açılır. JPEG küçük açılıyor ama PNG/WebP tam boyutta açılmak
# zorunda; 59 MP bir PNG ~180 MB tutar, bu sınır olmadan eşzamanlı istekler konteyneri öldürür.
# Küçük sunucuda (Render ücretsiz, 512 MB) DECODE_SLOTS=1 verilir.
decode_slots = threading.BoundedSemaphore(int(os.environ.get("DECODE_SLOTS", "2")))
EXIF_ORIENTATION = 0x0112
# Docker'da env'den gelir; yerelde ayarlanmamışsa `python fetch_model.py`'nin indirdiği dosya.
MODEL_PATH = os.environ.get(
    "MODEL_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "best.pt"),
)

app = FastAPI(title="Pothole API")

# Model uygulama açılırken bir kere yüklenir; her istekte yeniden yüklenmez.
model = YOLO(MODEL_PATH)
# Aynı model nesnesi thread'ler arasında güvenli değil; çağrıları sıraya sokar.
model_lock = threading.Lock()


def reject(status_code, detail, filename):
    logger.warning("%s rejected (%d): %s", filename, status_code, detail)
    raise HTTPException(status_code=status_code, detail=detail)


INDEX_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")


@app.get("/", include_in_schema=False)
def index():
    # Tek sayfalık demo arayüzü: fotoğraf yükler, /inspect'i çağırır, kutuları resmin üstüne çizer.
    return FileResponse(INDEX_HTML, media_type="text/html")


@app.get("/example.jpg", include_in_schema=False)
def example_photo():
    # Sayfa boş açılmasın diye gösterilen örnek fotoğraf; sonucu sayfaya gömülü.
    return FileResponse(os.path.join(os.path.dirname(INDEX_HTML), "example.jpg"), media_type="image/jpeg")


@app.get("/health")
def health():
    return {"status": "ok"}


def read_image(file):
    """Yüklenen dosyayı doğrular, küçültür. (resim, orijinal genişlik, orijinal yükseklik, bayt) döner."""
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
    return img, orig_w, orig_h, len(data)


def run_detection(img):
    """Kutuları modelin gördüğü (küçültülmüş) resmin koordinatlarında, yuvarlamadan döner."""
    with model_lock:
        results = model(img, conf=0.25)
    detections = []
    for box in results[0].boxes:
        detections.append({
            "box": box.xyxy[0].tolist(),
            "confidence": round(float(box.conf[0]), 3),
            "class": model.names[int(box.cls[0])],
        })
    return detections


def to_original_scale(detections, img, orig_w, orig_h):
    # Model küçültülmüş resmi gördü; kutuları kullanıcının yüklediği resmin ölçeğine taşı.
    sx, sy = orig_w / img.width, orig_h / img.height
    return [
        {**d, "box": [round(d["box"][0] * sx), round(d["box"][1] * sy),
                      round(d["box"][2] * sx), round(d["box"][3] * sy)]}
        for d in detections
    ]


# async yerine def: FastAPI def endpoint'ini thread havuzunda çalıştırır,
# böylece model çalışırken sunucu diğer isteklere cevap verebilir.
@app.post("/detect")
def detect(file: UploadFile = File(...)):
    start = time.perf_counter()
    img, orig_w, orig_h, size = read_image(file)
    detections = to_original_scale(run_detection(img), img, orig_w, orig_h)

    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s | %d bytes | %dx%d (model %dx%d) | %d potholes | %.0f ms",
        file.filename, size, orig_w, orig_h, img.width, img.height, len(detections), elapsed_ms,
    )
    return {"count": len(detections), "detections": detections}


@app.post("/inspect")
def inspect(file: UploadFile = File(...)):
    """Tespit + görüntü-dil modeliyle hasar raporu. Rapor üretilemezse kutular yine döner."""
    start = time.perf_counter()
    img, orig_w, orig_h, size = read_image(file)
    model_space = run_detection(img)

    report, report_error = None, None
    if model_space:
        try:
            rounded = [{**d, "box": [round(v) for v in d["box"]]} for d in model_space]
            report = describer.describe(img, rounded)
        except describer.DescriberError as e:
            report_error = str(e)
            logger.warning("%s | report failed: %s", file.filename, e)
    # Çukur yoksa dil modeli çağrılmaz: ücretsiz kota boşa harcanmaz.

    elapsed_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s | inspect | %d potholes | severity %s | %.0f ms",
        file.filename, len(model_space), report and report["severity"], elapsed_ms,
    )
    detections = to_original_scale(model_space, img, orig_w, orig_h)
    return {"count": len(detections), "detections": detections,
            "report": report, "report_error": report_error}
