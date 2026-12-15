"""/inspect testleri. Gemini hiç çağrılmaz: describer.describe sahte fonksiyonla değiştirilir.

Gerçek modelle kalite ölçümü ayrı: eval/ klasörü (ücretsiz kotayı harcar, elle çalıştırılır).
"""
import io
import os
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import describer
import main

client = TestClient(main.app, raise_server_exceptions=False)

SAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "sample.jpg")
RAW = open(SAMPLE, "rb").read()
FAKE_REPORT = {"summary": "two potholes", "severity": 4, "damage_types": ["pothole"],
               "recommended_action": "patch this week", "model": "fake"}


def inspect(data=RAW, name="foto.jpg"):
    return client.post("/inspect", files={"file": (name, data)})


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(img, detections):
        seen.append((img.size, detections))
        return dict(FAKE_REPORT)

    monkeypatch.setattr(describer, "describe", fake)
    return seen


def test_rapor_ve_kutular_birlikte_doner(calls):
    r = inspect()
    assert r.status_code == 200
    body = r.json()
    assert body["report"] == FAKE_REPORT and body["report_error"] is None
    assert body["count"] == 2 and len(calls) == 1


def test_kutular_detect_ile_ayni(calls):
    detect = client.post("/detect", files={"file": ("foto.jpg", RAW)}).json()["detections"]
    assert inspect().json()["detections"] == detect


def test_dil_modeline_giden_kutular_gonderilen_resmin_icinde(calls):
    # Büyük resim küçültülerek gider; kutular küçük resmin koordinatlarında olmalı, orijinalin değil.
    buf = io.BytesIO()
    Image.open(SAMPLE).resize((2560, 2560)).save(buf, "JPEG")
    inspect(buf.getvalue())
    (w, h), dets = calls[0]
    assert max(w, h) <= main.MAX_SIDE
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        assert 0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h
        assert all(isinstance(v, int) for v in d["box"])


def test_cukur_yoksa_dil_modeli_cagrilmaz(calls):
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), "gray").save(buf, "JPEG")
    body = inspect(buf.getvalue()).json()
    assert body["count"] == 0 and body["report"] is None and calls == []


def test_dil_modeli_cokerse_kutular_yine_doner(monkeypatch):
    def broken(img, detections):
        raise describer.DescriberError("Gemini returned HTTP 429")

    monkeypatch.setattr(describer, "describe", broken)
    r = inspect()
    assert r.status_code == 200
    assert r.json()["count"] == 2
    assert r.json()["report"] is None and "429" in r.json()["report_error"]


def test_bozuk_resim_inspectte_de_400(calls):
    assert inspect(b"resim degil", "x.txt").status_code == 400 and calls == []


# --- describer.describe birimi: ağ yerine sahte urlopen ---

class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def gemini_payload(obj):
    return json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]}}]}).encode()


@pytest.fixture
def small_img():
    return Image.new("RGB", (64, 64))


def test_anahtar_yoksa_acik_hata(monkeypatch, small_img):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(describer.DescriberError, match="not set"):
        describer.describe(small_img, [])


def test_severity_1_5_araligina_kirpilir(monkeypatch, small_img):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    body = {"summary": "s", "severity": 9, "damage_types": [], "recommended_action": "a"}
    monkeypatch.setattr(describer.urllib.request, "urlopen", lambda req, timeout: FakeResp(gemini_payload(body)))
    assert describer.describe(small_img, [])["severity"] == 5


def test_bozuk_cevap_describer_error(monkeypatch, small_img):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(describer.urllib.request, "urlopen", lambda req, timeout: FakeResp(b'{"candidates": []}'))
    with pytest.raises(describer.DescriberError, match="parsed"):
        describer.describe(small_img, [])


def test_http_hatasinda_anahtar_mesaja_sizmaz(monkeypatch, small_img):
    monkeypatch.setenv("GEMINI_API_KEY", "GIZLI-ANAHTAR")

    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 429, "quota GIZLI-ANAHTAR", {}, None)

    monkeypatch.setattr(describer.urllib.request, "urlopen", fail)
    with pytest.raises(describer.DescriberError) as e:
        describer.describe(small_img, [])
    assert "429" in str(e.value) and "GIZLI" not in str(e.value)


def test_arayuz_sayfasi_servis_edilir():
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert 'fetch("/inspect"' in r.text
    img = client.get("/example.jpg")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"


def test_503te_bir_kez_yeniden_dener(monkeypatch, small_img):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(describer, "RETRY_WAIT_S", 0)
    body = {"summary": "s", "severity": 3, "damage_types": [], "recommended_action": "a"}
    calls = []

    def flaky(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        return FakeResp(gemini_payload(body))

    monkeypatch.setattr(describer.urllib.request, "urlopen", flaky)
    assert describer.describe(small_img, [])["severity"] == 3 and len(calls) == 2


def test_429da_yeniden_denemez(monkeypatch, small_img):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(describer, "RETRY_WAIT_S", 0)
    calls = []

    def quota(req, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 429, "quota", {}, None)

    monkeypatch.setattr(describer.urllib.request, "urlopen", quota)
    with pytest.raises(describer.DescriberError, match="429"):
        describer.describe(small_img, [])
    assert len(calls) == 1
