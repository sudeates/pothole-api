"""YOLO'nun bulduğu çukurları bir görüntü-dil modeline (Gemini) anlattırır.

Yeni bağımlılık yok: istek standart kütüphanenin urllib'iyle gider.
Testler `describe` fonksiyonunu sahte bir fonksiyonla değiştirir, gerçek API çağrılmaz.
"""
import base64
import io
import json
import os
import time
import urllib.error
import urllib.request

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TIMEOUT_S = 30
RETRIES = 1
RETRY_WAIT_S = 1.5


class DescriberError(Exception):
    """Açıklama üretilemedi; çağıran kutuları yine de döndürür."""


def _load_dotenv():
    # Yerelde .env'den okur; Docker/Spaces'te değişken zaten ortamda olur. Var olanı ezmez.
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()

# Modelin cevabı bu şemaya uymak zorunda; serbest metin ayrıştırmaya gerek kalmaz.
RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "severity": {"type": "INTEGER"},
        "damage_types": {"type": "ARRAY", "items": {"type": "STRING"}},
        "recommended_action": {"type": "STRING"},
    },
    "required": ["summary", "severity", "damage_types", "recommended_action"],
}

PROMPT = """You are a road maintenance inspector. A detector found {count} pothole(s) in this photo.
Boxes are [x1, y1, x2, y2] in pixels of the image you see ({width}x{height}):
{boxes}

Describe the road damage you actually see (the detector can be wrong).
severity: 1 = cosmetic, 3 = repair within weeks, 5 = immediate hazard to vehicles.
damage_types: short labels such as "pothole", "alligator cracking", "edge break".
recommended_action: one sentence for the maintenance crew."""


def describe(img, detections):
    """img: modele verilen küçültülmüş PIL resmi; detections: o resmin koordinatlarında kutular."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise DescriberError("GEMINI_API_KEY is not set")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    boxes = "\n".join(f"- {d['box']} (confidence {d['confidence']})" for d in detections)
    body = {
        "contents": [{"parts": [
            {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}},
            {"text": PROMPT.format(count=len(detections), width=img.width, height=img.height, boxes=boxes)},
        ]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0.2,
        },
    }
    req = urllib.request.Request(
        GEMINI_URL.format(model=GEMINI_MODEL),
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                payload = json.load(resp)
            break
        except urllib.error.HTTPError as e:
            # 500/503 = Gemini o an meşgul, bir kez daha denemeye değer. 429 (kota) tekrar denenince düzelmez.
            if e.code in (500, 503) and attempt < RETRIES:
                time.sleep(RETRY_WAIT_S)
                continue
            # Anahtar hata mesajına girmesin diye yalnız kod yazılır.
            raise DescriberError(f"Gemini returned HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise DescriberError(f"Gemini unreachable: {type(e).__name__}") from None

    try:
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        result = json.loads(text)
        result["severity"] = max(1, min(5, int(result["severity"])))
    except (KeyError, IndexError, ValueError, TypeError):
        raise DescriberError("Gemini response could not be parsed") from None
    result["model"] = GEMINI_MODEL
    return result
