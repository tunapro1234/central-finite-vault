"""Beslenme / takviye (cfv-main 8 Ara, A): /saglik gün gün satırları + mini zaman çizgisi; bakım formülü; takviye ve
kcal YALNIZ /saglik'te — /zaman, /api/lanes ve gizli linkli statik sayfalara girmez. Yalnız sentetik veri."""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest  # noqa: E402

from cfv import beslenme as bs  # noqa: E402
from cfv_site import saglik as sg  # noqa: E402

BUGUN = dt.date(2030, 3, 10)
TKV = "ZTKV-takviye-xyz"
GIZLI = "GIZLI-YEMEK-abc"
KOK = Path(__file__).resolve().parents[1]


def _yaz(p: Path, rs: list[dict]) -> Path:
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [{"tip": "meta", "synthetic": True}] + rs),
                 encoding="utf-8")
    return p


def _ogun(t, saat, kcal, prot, kaf=None):
    return {"tip": "ogun", "tarih": t, "saat": saat, "ogun": GIZLI, "yiyecek": GIZLI, "kcal": kcal, "protein_g": prot,
            "karb_g": 50, "yag_g": 10, "kafein_mg": kaf, "not": GIZLI}


@pytest.fixture
def diet(tmp_path):
    d = lambda k: (BUGUN - dt.timedelta(days=k)).isoformat()  # noqa: E731
    rs = [{"tip": "tarti", "tarih": d(9), "kg": 80.0, "kosul": "standart", "not": GIZLI},
          # dün: günlük satır var, adım YOK (Zepp kapalı), 3 öğün → tam
          {"tip": "gun", "tarih": d(1), "kcal": 2000, "protein_g": 120, "adim": None, "bakim_kcal": 2500,
           "kilo_kg": None, "kilo_kosul": None, "not": GIZLI, "kilo_not": GIZLI},
          _ogun(d(1), "08:00", 600, 40, 100), _ogun(d(1), "13:00", 800, 50), _ogun(d(1), "20:00", 600, 30, 60),
          # 2 gün önce: günlük satır yok, 2 öğün → kcal öğünlerden, kayıt eksik
          _ogun(d(2), "9:15", 700, 30), _ogun(d(2), "19.30", 900, 40),
          # 3 gün önce: adım var, açık işaret "eksik"
          {"tip": "gun", "tarih": d(3), "kcal": 1800, "protein_g": 100, "adim": 10000, "kayit": "eksik"},
          {"tip": "takviye", "tarih": d(1), "saat": "08:30", "ad": TKV, "doz": 5, "birim": "g", "not": GIZLI},
          {"tip": "takviye", "tarih": d(2), "saat": None, "ad": TKV, "doz": 5, "birim": "g"},
          {"tip": "takviye", "tarih": d(2), "saat": "10:00", "ad": "   ", "doz": 1}]       # adsız: atlanır
    p = _yaz(tmp_path / "diet.jsonl", rs)
    b = tmp_path / "beden.json"
    b.write_text(json.dumps({"synthetic": True, "boy_cm": 180, "dogum": "2005-03-10", "cinsiyet": "e"}))
    return p, b


# ------------------------------------------------------------------ formül
def test_mifflin_ve_bakim():
    assert bs.mifflin_bmr(80, 180, 25, "e") == pytest.approx(1805)
    assert bs.mifflin_bmr(60, 165, 30, "k") == pytest.approx(600 + 1031.25 - 150 - 161)
    B = {"boy_cm": 180, "dogum": dt.date(2005, 3, 10), "cinsiyet": "e"}
    gun = dt.date(2030, 3, 10)                                             # tam 25 yaş
    taban = bs.mifflin_bmr(80, 180, (gun - B["dogum"]).days / 365.25, "e") * 1.2
    assert bs.bakim_kcal(80, B, gun, aktif_kcal=300) == (pytest.approx(taban + 300), False)
    assert bs.bakim_kcal(80, B, gun, adim=10000) == (pytest.approx(taban + 400), False)   # adım × 0,04
    assert bs.bakim_kcal(80, B, gun) == (pytest.approx(taban), True)                      # hareket yok → yaklaşık
    assert bs.bakim_kcal(None, B, gun) == (None, False) and bs.bakim_kcal(80, None, gun) == (None, False)


def test_beden_dosyasi(tmp_path):
    p = tmp_path / "b.json"
    p.write_text(json.dumps({"boy_cm": 180, "dogum_yili": 2000, "cinsiyet": "e"}))
    assert bs.beden_oku(p, sentetik_sart=True) is None                     # sentetik işaretsiz: yok sayılır
    assert bs.beden_oku(p, sentetik_sart=False)["dogum"] == dt.date(2000, 7, 1)
    p.write_text(json.dumps({"boy_cm": 9, "dogum_yili": 2000, "cinsiyet": "e"}))
    assert bs.beden_oku(p, sentetik_sart=False) is None
    assert bs.beden_oku(tmp_path / "yok.json", sentetik_sart=False) is None
    assert not re.search(r"boy_cm\"?\s*[:=]\s*\d", (KOK / "src" / "cfv" / "beslenme.py").read_text().split('"""')[2])


# ------------------------------------------------------------------ okuma + gün gün
def test_diet_oku_takviye_ogun(diet):
    D = sg.diet_oku(diet[0], True)
    assert GIZLI not in json.dumps(D, ensure_ascii=False)                  # yiyecek / öğün adı / not okunmaz
    assert [k["ad"] for k in D["takviye"]] == [TKV, TKV]
    assert {o["saat"] for o in D["ogun"]} == {"08:00", "13:00", "20:00", "09:15", "19:30"}
    G = {g["tarih"]: g for g in D["gun"]}
    iki = (BUGUN - dt.timedelta(days=2)).isoformat()
    assert G[iki]["kcal"] == 1600 and G[iki]["protein_g"] == 70 and G[iki]["ogun_n"] == 2   # öğün toplamı
    assert G[(BUGUN - dt.timedelta(days=1)).isoformat()]["kafein_mg"] == 160


def test_gunluk_satirlari(diet):
    D = sg.diet_oku(diet[0], True)
    B = bs.beden_oku(diet[1], sentetik_sart=True)
    R = sg.gunluk(D, BUGUN, 14, B)
    assert len(R) == 14 and R[0]["tarih"] == BUGUN.isoformat()
    bugun, dun, iki, uc = R[0], R[1], R[2], R[3]
    assert bugun["kayit"] == "sürüyor" and dun["kayit"] == "tam" and iki["kayit"] == "eksik" and uc["kayit"] == "eksik"
    assert R[5]["kayit"] == "yok" and R[5]["kcal"] is None
    assert dun["adim"] is None and dun["yaklasik"]                          # adım yok: sıfır değil, yaklaşık bakım
    taban, _ = bs.bakim_kcal(80.0, B, BUGUN - dt.timedelta(days=1))
    assert dun["denge"] == pytest.approx(2000 - taban)                     # formül cfv-diet'in 2500'ünü ezer
    assert uc["denge"] == pytest.approx(1800 - bs.bakim_kcal(80.0, B, BUGUN - dt.timedelta(days=3), adim=10000)[0])
    R2 = sg.gunluk(D, BUGUN, 14, None)                                     # beden dosyası yok → cfv-diet bakımı
    assert R2[1]["denge"] == -500 and not R2[1]["yaklasik"]


def test_saglik_sayfasi_gun_gun_ve_mini(diet, tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_DIET", str(diet[0]))
    monkeypatch.setenv("CFV_BEDEN", str(diet[1]))
    for env in ("CFV_SITE_UYKU", "CFV_SITE_ZIHIN"):
        monkeypatch.setenv(env, str(tmp_path / "yok"))
    html = sg.sayfa(sg.topla(BUGUN, 30, sentetik_sart=True))
    assert "Gün gün" in html and html.count('class="g-satir"') == 14
    gun = html.split("Gün gün", 1)[1].split("</section>", 1)[0]
    dun = gun.split('class="g-satir"')[2]
    assert '<span class="g-yok">—</span>' in dun and ">0<" not in dun     # eksik adım "—"
    assert "açık" in dun and "≈" in dun and 'title="kayıt tam"' in dun
    assert TKV in html and html.count('class="m-takviye') == 4  # geniş + dar and "saatsiz" in html
    assert GIZLI not in html and "<script" not in html



def test_saatsiz_kayitta_cizelge_yok_takviye_satiri_var(tmp_path, monkeypatch):
    """Gerçek veride öğün saati henüz yok: boş çizelge çizilmez, takviye sayımı kalır; bakımsız gün denge '—'."""
    d = lambda k: (BUGUN - dt.timedelta(days=k)).isoformat()  # noqa: E731
    p = _yaz(tmp_path / "d.jsonl", [_ogun(d(1), None, 700, 40), _ogun(d(1), None, 900, 50),
                                    {"tip": "takviye", "tarih": d(1), "saat": None, "ad": TKV, "doz": 1, "birim": "g"}])
    monkeypatch.setenv("CFV_SITE_DIET", str(p))
    for env in ("CFV_BEDEN", "CFV_SITE_UYKU", "CFV_SITE_ZIHIN"):
        monkeypatch.setenv(env, str(tmp_path / "yok"))
    html = sg.sayfa(sg.topla(BUGUN, 30, sentetik_sart=True))
    assert "m-ogun" not in html and "m-takviye" not in html
    assert f"Takviye, 7 gün: {TKV} 1" in html
    dun = html.split("Gün gün", 1)[1].split('class="g-satir"')[2]
    assert '<b><span class="g-yok">—</span></b>' in dun
    assert 'class="g-kayit yok"' in html          # veri olmayan gün "eksik" gibi çizilmez


def test_sentetik_uretici_takviye(tmp_path, monkeypatch):
    sg.sentetik_uret(tmp_path / "s", seed=3, bugun=BUGUN)
    ham = [json.loads(x) for x in (tmp_path / "s" / "diet.jsonl").read_text().splitlines()]
    yeni = (BUGUN - dt.timedelta(days=sg.SENTETIK_YENI_GUN)).isoformat()
    tk = [r for r in ham if r["tip"] == "takviye"]
    assert {r["kaynak"] for r in tk} == {"wa", "eski"} and all("not" in r for r in tk)
    assert all(r["saat"] is None and r["doz"] is None for r in tk if r["kaynak"] == "eski")
    assert all(r["tarih"] >= yeni for r in tk if r["kaynak"] == "wa")
    og = [r for r in ham if r["tip"] == "ogun"]
    assert all(r[k] is None for r in og if r["tarih"] < yeni for k in ("saat", "karb_g", "yag_g", "kafein_mg"))
    D = sg.diet_oku(tmp_path / "s" / "diet.jsonl", True)
    assert D["takviye"] and all(o["saat"] for o in D["ogun"] if o["tarih"] >= yeni)
    assert all("not" not in k for k in D["takviye"])
    assert any(g["adim"] is None for g in D["gun"]) and any(g["adim"] for g in D["gun"])
    assert bs.beden_oku(tmp_path / "s" / "beden.json", sentetik_sart=True)


# ------------------------------------------------------------------ yalıtım: takviye / kcal yalnız /saglik
YASAK = re.compile(r"takviye|ZTKV|kcal|kafein|protein", re.I)


def test_zaman_ve_api_takviye_kcal_gormez(tmp_path, monkeypatch, diet):
    import threading
    from http.server import ThreadingHTTPServer

    from cfv_site import auth as authmod, synth
    from cfv_site.data import Store
    from cfv_site.decisions import Decisions
    from cfv_site.server import App, make_handler
    db = tmp_path / "cfv.sqlite"
    synth.generate(db, scale=0.2, seed=3)
    monkeypatch.setenv("CFV_SITE_DIET", str(diet[0]))
    monkeypatch.setenv("CFV_BEDEN", str(diet[1]))
    a = authmod.Auth(tmp_path / "st")
    a.set_password("sentetik-parola-1234567")
    app = App(Store(db, Decisions(tmp_path / "d.sqlite"), require_synthetic=True), a)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    port = httpd.server_address[1]
    org = f"http://127.0.0.1:{port}"
    app.origins = {org}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    import http.client

    def iste(m, yol, govde=None, bas=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request(m, yol, body=govde, headers=bas or {})
        r = c.getresponse()
        return r, r.read()
    try:
        r, _ = iste("POST", "/login", "password=sentetik-parola-1234567",
                    {"Content-Type": "application/x-www-form-urlencoded", "Origin": org})
        cerez = r.getheader("Set-Cookie").split(";")[0]
        meta = json.loads(iste("GET", "/api/meta", None, {"Cookie": cerez})[1])
        a0, a1 = meta["first"], meta["last"]
        g = (dt.date.fromisoformat(a1) - dt.timedelta(days=1)).isoformat()
        yollar = ["/zaman", "/static/app.js", f"/api/lanes?from={a0}&to={a1}&step=week",
                  f"/api/lanes?from={g}&to={a1}&step=day", f"/api/saat?from={g}&to={g}",
                  f"/api/window?from={g}&to={a1}", f"/api/density?from={a0}&to={a1}", "/api/donemler", "/api/meta"]
        for y in yollar:
            r, b = iste("GET", y, None, {"Cookie": cerez})
            assert r.status == 200, y
            assert not YASAK.search(b.decode("utf-8", "replace")), y
        r, b = iste("GET", "/saglik", None, {"Cookie": cerez})                # kontrol: /saglik'te var
        assert r.status == 200 and TKV in b.decode()
    finally:
        httpd.shutdown()


def test_zaman_kodu_beslenme_okumaz():
    """Zaman çizgisi ve gizli link üreticileri diyet/takviye kaynağına hiç dokunmaz (kaynak düzeyinde)."""
    site = KOK / "src" / "site" / "cfv_site"
    for ad in ("seritler.py", "saat.py", "donemler.py", "data.py", "gelecek.py", "gidis.py", "static/app.js"):
        kod = (site / ad).read_text(encoding="utf-8")
        for yasak in ("CFV_SITE_DIET", "diet.jsonl", "import beslenme", "cfv.beslenme", "diet_oku", "takviye_etki", "takviye-etki", "CFV_BEDEN", '"takviye"', "'takviye'"):
            assert yasak not in kod, (ad, yasak)


def test_gidis_sayfasi_takviye_kcal_yok(diet, tmp_path, monkeypatch):
    from test_gidis import BUGUN as GB, ortam as _ortam  # noqa: F401
    from cfv.timeutil import DEFAULT_TZ
    from cfv_site import gidis as gd
    import inspect
    fixture_fn = getattr(_ortam, "__wrapped__", _ortam)
    params = inspect.signature(fixture_fn).parameters
    fixture_fn(*[{"tmp_path": tmp_path, "monkeypatch": monkeypatch}[p] for p in params])
    monkeypatch.setenv("CFV_SITE_DIET", str(diet[0]))
    html = gd.sayfa(gd.topla(GB, dt.datetime.combine(GB, dt.time(8), DEFAULT_TZ)))
    assert not YASAK.search(html)
