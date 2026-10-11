import io

import pytest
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


def buyut(kat, fmt="JPEG", rotate=0, exif_orientation=None, kirp=None):
    img = Image.open(SAMPLE).convert("RGB")
    if kirp:
        img = img.crop(kirp)
    img = img.resize((img.width * kat, img.height * kat), Image.BICUBIC)
    if rotate:
        img = img.rotate(rotate, expand=True)
    buf = io.BytesIO()
    kw = {"quality": 95} if fmt == "JPEG" else {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kw["exif"] = exif.tobytes()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def kutular_yakin(a, b, tol):
    a, b = sorted(a), sorted(b)
    assert len(a) == len(b), (a, b)
    for ka, kb in zip(a, b):
        assert all(abs(x - y) <= tol for x, y in zip(ka, kb)), (ka, kb)


def test_buyuk_jpeg_kutulari_orijinal_resim_olceginde():
    # Resim içeride küçültülse bile kutular gönderilen resmin piksel koordinatlarında dönmeli.
    direct = main.model(SAMPLE, conf=0.25, verbose=False)[0].boxes.xyxy.round().tolist()
    api = [d["box"] for d in post(buyut(4)).json()["detections"]]
    kutular_yakin(api, [[v * 4 for v in k] for k in direct], tol=0.015 * 2560)


def test_buyuk_png_kutulari_orijinal_resim_olceginde():
    direct = main.model(SAMPLE, conf=0.25, verbose=False)[0].boxes.xyxy.round().tolist()
    api = [d["box"] for d in post(buyut(3, "PNG"), "buyuk.png").json()["detections"]]
    kutular_yakin(api, [[v * 3 for v in k] for k in direct], tol=0.015 * 1920)


def test_buyuk_ve_exif_ile_donuk_resim_ayni_kutulari_verir():
    duz = [d["box"] for d in post(buyut(4)).json()["detections"]]
    donuk = [d["box"] for d in post(buyut(4, rotate=90, exif_orientation=6)).json()["detections"]]
    kutular_yakin(donuk, duz, tol=0.015 * 2560)


@pytest.mark.parametrize("orientation, rotate", [(6, 90), (8, 270)])
def test_kare_olmayan_buyuk_dikey_telefon_fotosu_ayni_kutulari_verir(orientation, rotate):
    # Örnek resim kare; en-boy yer değiştirmesi ancak kare olmayan resimde sınanabilir.
    kirp = (0, 80, 640, 560)  # 640x480
    duz = post(buyut(4, kirp=kirp)).json()["detections"]
    donuk = post(buyut(4, kirp=kirp, rotate=rotate, exif_orientation=orientation)).json()["detections"]
    assert duz, "kırpılmış resimde kutu kalmadı, kırpma alanını değiştir"
    kutular_yakin([d["box"] for d in donuk], [d["box"] for d in duz], tol=0.015 * 2560)


def test_model_buyuk_resmi_kucultulmus_gorur(monkeypatch):
    # 59 MP resmi tam boyutta bellekte tutmak eşzamanlı isteklerde konteyneri öldürüyordu (OOM).
    gorulen = []
    gercek = main.model

    def kaydeden(img, **kw):
        gorulen.append(img.size)
        return gercek(img, **kw)

    monkeypatch.setattr(main, "model", kaydeden)
    monkeypatch.setattr(main.model, "names", gercek.names, raising=False)
    assert post(buyut(4)).status_code == 200
    assert max(gorulen[0]) <= main.MAX_SIDE


def test_sinirin_ustunde_ama_pillow_alarmi_altinda_resim_400():
    # 9000x9000 = 81 MP: Pillow'un kendi sınırının (89 MP) altında, bizim 60 MP sınırımızın üstünde.
    buf = io.BytesIO()
    Image.new("1", (9000, 9000)).save(buf, "PNG")
    assert post(buf.getvalue(), "buyuk.png").status_code == 400
