import io

from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from ultralytics import YOLO

MODEL_PATH = r"C:\Staj projeleri\pothole_detection\runs\reviewed-v1-baseline_20260915_223719_077806\weights\best.pt"

app = FastAPI(title="Pothole API")

# Model uygulama açılırken bir kere yüklenir; her istekte yeniden yüklenmez.
model = YOLO(MODEL_PATH)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/detect")
async def detect(file: UploadFile = File(...)):
    data = await file.read()
    try:
        img = Image.open(io.BytesIO(data)).convert("RGB")
    except UnidentifiedImageError:
        raise HTTPException(status_code=400, detail="Dosya bir resim değil")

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

    return {"count": len(detections), "detections": detections}
