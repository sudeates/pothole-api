"""Eğitilmiş modeli GitHub Release'ten indirir ve SHA256 ile doğrular.

Kullanım: python fetch_model.py [hedef_yol, varsayılan models/best.pt]
Yeni model yayınlanınca sadece aşağıdaki iki sabit değişir.
"""
import hashlib
import os
import sys
import urllib.request

MODEL_URL = "https://github.com/sudeates/pothole-detection/releases/download/model-v1.1/pothole-yolov8n-v1.1.pt"
MODEL_SHA256 = "c5d55ca872f77b1111f6535792bc598abcdeb90eea98c1b737cca671474f54ce"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main(dest):
    # Dosya zaten doğruysa tekrar indirme.
    if os.path.exists(dest):
        with open(dest, "rb") as f:
            if sha256(f.read()) == MODEL_SHA256:
                print(f"{dest} already up to date")
                return

    with urllib.request.urlopen(MODEL_URL, timeout=60) as r:
        data = r.read()
    digest = sha256(data)
    # Hash tutmuyorsa (dosya değişmiş veya yarım inmiş) yazma, build'i kır.
    if digest != MODEL_SHA256:
        sys.exit(f"Model SHA256 mismatch: expected {MODEL_SHA256}, got {digest}")

    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    # Önce geçici dosyaya yaz: yarıda kesilirse eski model bozulmasın.
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    print(f"Downloaded {dest} ({len(data) / 1e6:.1f} MB, sha256 ok)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "models/best.pt")
