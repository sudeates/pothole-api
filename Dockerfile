FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    # Ultralytics eksik paket görünce çalışma anında pip install yapmasın.
    YOLO_AUTOINSTALL=False \
    # Ultralytics ayar dosyasını yazabileceği bir yere koysun (kullanıcı root değil).
    YOLO_CONFIG_DIR=/tmp/Ultralytics \
    MODEL_PATH=/app/models/best.pt \
    # glibc her thread'e ayrı bellek havuzu açıp boşalanı geri vermiyor; 8 eşzamanlı büyük
    # resimde tepe bellek 1,9 GB'tan 0,9 GB'a indi (ölçüm 2026-10-11).
    MALLOC_ARENA_MAX=2

WORKDIR /app

# torch'un CPU sürümü: CUDA sürümü imajı birkaç GB büyütür, sunucuda GPU yok.
RUN pip install torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
# opencv-python ekran kütüphaneleri (libGL) ister; sunucuda headless sürümü yeterli.
RUN pip install -r requirements.txt \
    && pip uninstall -y opencv-python \
    && pip install opencv-python-headless==5.0.0.93

# Model git'te değil, eğitim reposunun GitHub Release'inde; hash tutmazsa build kırılır.
# main.py'den önce: kod değişince model katmanı cache'ten gelir, yeniden inmez.
COPY fetch_model.py .
RUN python fetch_model.py models/best.pt

COPY main.py describer.py ./
COPY static/ static/

RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health')"

# Cloud Run portu PORT değişkeniyle verir; yoksa 8000. exec: uvicorn PID 1 olur, SIGTERM'i doğrudan alır.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
