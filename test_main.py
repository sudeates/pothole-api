import io

from fastapi.testclient import TestClient
from PIL import Image

import main

client = TestClient(main.app, raise_server_exceptions=False)

SAMPLE = r"C:\Staj projeleri\pothole_detection\data\MWPD_reviewed_v1\valid\images\107_jpg.rf.107aa4b2cfce35c41916fe427e216b52.jpg"
RAW = open(SAMPLE, "rb").read()


def post(data, name="foto.jpg"):
    return client.post("/detect", files={"file": (name, data)})


def test_health():
    assert client.get("/health").status_code == 200


def test_normal_foto_200_ve_kutular():
    r = post(RAW)
    assert r.status_code == 200
    assert r.json()["count"] == 2


def test_api_ile_dogrudan_model_ayni_kutulari_verir():
    direct = main.model(SAMPLE, conf=0.25, verbose=False)[0].boxes.xyxy.round().tolist()
    api = [d["box"] for d in post(RAW).json()["detections"]]
    assert api == direct


def test_resim_olmayan_dosya_400():
    assert post(b"bu bir resim degil", "x.txt").status_code == 400


def test_bos_dosya_400():
    assert post(b"").status_code == 400


def test_yarida_kesilmis_resim_400():
    assert post(RAW[: len(RAW) // 2]).status_code == 400


def test_dev_piksel_boyutlu_resim_400():
    buf = io.BytesIO()
    Image.new("1", (20000, 20000)).save(buf, "PNG")
    assert post(buf.getvalue(), "bomba.png").status_code == 400


def test_cok_buyuk_dosya_413():
    assert post(b"0" * (10 * 1024 * 1024 + 1)).status_code == 413


def test_exif_yonu_uygulanir():
    # Fotoğrafı yan kaydedip "90 derece çevir" etiketi ekliyoruz; telefonların yaptığı gibi.
    rotated = Image.open(SAMPLE).rotate(90, expand=True)
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    rotated.save(buf, "JPEG", exif=exif.tobytes())
    assert post(buf.getvalue()).json()["count"] == 2


def test_sinirin_ustunde_ama_pillow_alarmi_altinda_resim_400():
    # 9000x9000 = 81 MP: Pillow'un kendi sınırının (89 MP) altında, bizim 60 MP sınırımızın üstünde.
    buf = io.BytesIO()
    Image.new("1", (9000, 9000)).save(buf, "PNG")
    assert post(buf.getvalue(), "buyuk.png").status_code == 400
