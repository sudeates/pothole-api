#!/bin/bash
# Bellek tavanı testi: her senaryo için temiz konteyner açar, eşzamanlı /detect istekleri atar,
# cgroup'un tepe belleğini (memory.peak) okur. Birim testleri bellek davranışını ölçmez;
# main.py'de resim açma kısmı (draft, thumbnail, decode_slots) veya Dockerfile'da MALLOC_ARENA_MAX
# değişirse bunu çalıştır.
#
# Kullanım (Git Bash, repo kökünden):  bash bench/bellek_testi.sh [bellek_sınırı, varsayılan 2g]
# 2026-10-11 ölçümü (2g): boşta ~200 MB, 8x 59 MP JPEG ~0,4 GB, 16x 59 MP PNG 0,9-1,1 GB
# (çalıştırmadan çalıştırmaya oynuyor), ölüm yok.
# Düzeltme öncesi 8x 59 MP JPEG 5 GB'a çıkıp konteyneri öldürüyordu.
set -u
LIMIT="${1:-2g}"
IMAGE=pothole-api
PORT=18100
WORK="$(mktemp -d)"
# Git Bash'te /tmp/... yolunu Docker'ın anlayacağı C:/... biçimine çevir (Linux/macOS'ta aynen kalır).
MOUNT="$(cygpath -m "$WORK" 2>/dev/null || echo "$WORK")"
export MSYS_NO_PATHCONV=1
trap 'docker rm -f bench-mem >/dev/null 2>&1; rm -rf "$WORK"' EXIT

mb() { awk '{printf "%.0f MB", $1/1048576}'; }

echo "Test resimleri üretiliyor..."
docker run --rm --user root -v "$MOUNT:/w" "$IMAGE" python -c "
from PIL import Image, ImageDraw
im = Image.new('RGB', (8800, 6700), (120, 120, 120)); d = ImageDraw.Draw(im)
for x in range(0, 8800, 1500):
    for y in range(0, 6700, 1500):
        d.ellipse((x, y, x + 600, y + 400), fill=(40, 40, 40))
im.save('/w/big_59mp.png', optimize=True)    # 59 MP ama ~0,2 MB: 10 MB sınırına takılmaz
im.save('/w/big_59mp.jpg', quality=85)
im.resize((4000, 3000)).save('/w/phone_12mp.jpg', quality=85)
" >/dev/null 2>&1
[ -f "$WORK/big_59mp.png" ] || { echo "Test resimleri üretilemedi ($MOUNT)"; exit 1; }

scenario() {  # ad, eşzamanlı istek sayısı, resim
  local name="$1" n="$2" file="$3"
  docker run -d --rm --name bench-mem -p "$PORT:8000" --memory "$LIMIT" --memory-swap "$LIMIT" "$IMAGE" >/dev/null
  for _ in $(seq 1 60); do curl -sf "localhost:$PORT/health" >/dev/null && break; sleep 1; done
  local codes=""
  if [ "$n" -gt 0 ]; then
    for i in $(seq 1 "$n"); do
      curl -s -o /dev/null -w "%{http_code}\n" -F "file=@$MOUNT/$file" "localhost:$PORT/detect" > "$WORK/code_$i" &
    done
    wait
    codes=$(cat "$WORK"/code_* | sort | uniq -c | tr -s ' ' | tr '\n' ',')
    rm -f "$WORK"/code_*
  fi
  local peak state
  peak=$(docker exec bench-mem cat /sys/fs/cgroup/memory.peak 2>/dev/null | mb)
  state=$(docker inspect -f 'oom={{.State.OOMKilled}}' bench-mem 2>/dev/null || echo "KONTEYNER ÖLDÜ")
  printf "%-20s tepe=%-9s kodlar=[%s] %s\n" "$name" "${peak:-?}" "$codes" "$state"
  docker stop -t 5 bench-mem >/dev/null 2>&1; sleep 2
}

echo "Bellek sınırı: $LIMIT"
scenario "boşta"         0 ""
scenario "1x 12MP JPEG"  1 phone_12mp.jpg
scenario "4x 12MP JPEG"  4 phone_12mp.jpg
scenario "8x 59MP JPEG"  8 big_59mp.jpg
scenario "8x 59MP PNG"   8 big_59mp.png
scenario "16x 59MP PNG" 16 big_59mp.png
