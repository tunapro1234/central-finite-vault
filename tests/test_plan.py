"""Faz 2 (arayüz): Yarını kur plan düzenleyici (yarin.py, plan.css, plan.js). Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

import pytest  # noqa: E402

from cfv.timeutil import DEFAULT_TZ  # noqa: E402
from cfv_site import kayit, yarin  # noqa: E402

KOK = Path(__file__).resolve().parents[1]
STATIC = KOK / "src" / "site" / "cfv_site" / "static"
BUGUN = dt.date(2026, 12, 5)            # Cmt
YARIN = BUGUN + dt.timedelta(days=1)    # Paz → hafta sonu
SIMDI = dt.datetime(2026, 12, 5, 21, 30, tzinfo=DEFAULT_TZ)
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)


@pytest.fixture(autouse=True)
def kayit_dizini(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "kayit"))
    monkeypatch.setenv("CFV_SITE_KAYIT", str(tmp_path / "gercek-olmamali"))
    return tmp_path


def _sayfa(g=YARIN):
    return yarin.sayfa(g, True, None, "n0nce", BUGUN, simdi=SIMDI)


def test_plan_yok_uc_oneri_blogu():
    pzt, paz = dt.date(2026, 12, 7), dt.date(2026, 12, 6)          # yarın = ev hafta içi
    V = yarin.veri(pzt, True, None, paz, simdi=SIMDI)
    assert V["kaydedildi"] is False and V["surum"] == 0
    assert len(V["bloklar"]) == 3
    assert all(b["kat"] == "Üretim" for b in V["bloklar"])          # okul günü değil → Üretim
    assert (V["lo"], V["hi"]) == (160, 260)                          # 210 ±%25, 5'e yuvarlı
    for x, y in zip(V["bloklar"], V["bloklar"][1:]):
        assert x["b"] <= y["a"]
    h = yarin.sayfa(pzt, True, None, "n0nce", paz, simdi=SIMDI)
    assert h.count('class="blok"') == 3 and h.count('class="p-blok') == 3
    assert h.count("p-blok k-uretim oneri") == 3                      # kaydedilmemiş: kesik çerçeve
    assert "kaydedince plan olur" in h
    assert "Yarın · Pzt 7 Ara · ev hafta içi" in h
    assert "Gerçekçi odak" in h
    assert '/static/plan.js' in h and '/static/plan.css' in h
    assert "<script>" not in h and 'type="application/json"' not in h      # veri data-* ile
    assert 'data-bloklar="' in h


def test_hafta_sonu_basligi():
    V = yarin.veri(YARIN, True, None, BUGUN, simdi=SIMDI)
    assert 1 <= len(V["bloklar"]) <= 3                               # pencere.oner ne verirse
    assert "Yarın · Paz 6 Ara · hafta sonu" in _sayfa()


def test_okul_gunu_ders():
    sali = dt.date(2026, 12, 8)
    V = yarin.veri(sali, True, None, sali - dt.timedelta(days=1), simdi=SIMDI)
    assert V["tip"] == "okul günü"
    assert V["bloklar"] and all(b["kat"] == "Ders" for b in V["bloklar"])
    assert all(b["b"] <= 8 or b["a"] >= 17.5 for b in V["bloklar"])       # okul saatleri dışında


def test_bugun_basligi():
    h = _sayfa(BUGUN)
    assert "Bugünün planı" in h
    V = yarin.veri(BUGUN, True, None, BUGUN, simdi=SIMDI)
    assert all(b["a"] >= 21.5 for b in V["bloklar"])                       # şimdiden sonra


def test_kaydet_ve_surum():
    r = yarin.kaydet(YARIN, [{"id": "a1", "a": 10, "b": 11.5, "kat": "Ders"},
                             {"id": "a2", "a": 14, "b": 15, "kat": "Üretim"}], True, BUGUN)
    assert r["ok"] and r["toplam"] == 150 and r["surum"] == 1
    assert kayit.plan(YARIN, True) == r["bloklar"]
    r2 = yarin.kaydet(YARIN.isoformat(), [{"id": "a1", "a": 10, "b": 11.25, "kat": "Ders"}], True, BUGUN)
    assert kayit.plan_surum_sayisi(YARIN, True) == 2 and r2["toplam"] == 75
    h = _sayfa()
    assert "kaydedince plan olur" not in h and "2. sürüm" in h
    assert h.count('class="blok"') == 1
    yarin.kaydet(BUGUN, [], True, BUGUN)                                    # bugün de olur; boş plan geçerli
    assert kayit.plan(BUGUN, True) == []


@pytest.mark.parametrize("g,bloklar", [
    (YARIN, [{"a": 10, "b": 11, "kat": "Uyumak"}]),                        # geçersiz kat
    (YARIN, [{"a": 10, "b": 10.1, "kat": "Ders"}]),                        # < 15 dk
    (YARIN, [{"a": 10, "b": 12, "kat": "Ders"}, {"a": 11, "b": 13, "kat": "Üretim"}]),   # çakışma
    (YARIN, [{"a": 25, "b": 26, "kat": "Ders"}]),                          # aralık dışı
    (YARIN, [{"b": 11, "kat": "Ders"}]),                                   # eksik alan
    (YARIN, "değil"),
    (BUGUN - dt.timedelta(days=1), [{"a": 10, "b": 11, "kat": "Ders"}]),   # dün
    (BUGUN + dt.timedelta(days=2), [{"a": 10, "b": 11, "kat": "Ders"}]),   # öbür gün
])
def test_kaydet_gecersiz(g, bloklar):
    with pytest.raises(ValueError):
        yarin.kaydet(g, bloklar, True, BUGUN)
    assert kayit.plan_surum_sayisi(YARIN, True) == 0


def test_asim_amber_uyari():
    assert 'id="p-asim" hidden' in _sayfa()                                # öneri aralıkta → uyarı gizli
    yarin.kaydet(YARIN, [{"id": "x", "a": 9, "b": 12, "kat": "Ders"},
                         {"id": "y", "a": 13, "b": 15.5, "kat": "Üretim"}], True, BUGUN)   # 330 dk > 260
    h = _sayfa()
    assert "Planladığın 5 sa 30 dk · aralığın üstünde: 1 bloğu kısalt" in h
    assert 'id="p-asim" hidden' not in h and "pb-dolgu asti" in h
    yarin.kaydet(YARIN, [{"id": "x", "a": 8, "b": 12, "kat": "Ders"}, {"id": "y", "a": 13, "b": 17, "kat": "Ders"},
                         {"id": "z", "a": 18, "b": 22, "kat": "Ders"}], True, BUGUN)        # 720 dk → 3 blok
    assert "aralığın üstünde: 3 bloğu kısalt" in _sayfa()


def test_hex_ve_saglik_yok():
    for g in (YARIN, BUGUN):
        h = _sayfa(g)
        assert not HEX.findall(h), HEX.findall(h)[:5]
        assert not SAGLIK.search(h), SAGLIK.search(h)
    for p in (STATIC / "plan.css", STATIC / "plan.js", KOK / "src" / "site" / "cfv_site" / "yarin.py"):
        t = p.read_text(encoding="utf-8")
        assert not HEX.findall(t), (p.name, HEX.findall(t)[:5])
        assert not SAGLIK.search(t), (p.name, SAGLIK.search(t))


def test_takvim_yalniz_sinif():
    h = _sayfa()
    assert "Toplantı" in h and "Mola" in h
    V = yarin.veri(YARIN, True, None, BUGUN, simdi=SIMDI)
    assert all(set(e) == {"a", "b", "ad"} and e["ad"] in ("Toplantı", "Mola", "Etkinlik") for e in V["takvim"])


@pytest.mark.skipif(not shutil.which("node"), reason="node yok")
def test_plan_js_sozdizimi():
    p = subprocess.run(["node", "--input-type=module", "--check"], input=(STATIC / "plan.js").read_text(encoding="utf-8"),
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
