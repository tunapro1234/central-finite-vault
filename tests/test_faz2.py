"""Faz 2 (arayüz): öneri kuralları 1–8 (her biri ≥ 2 vaka), pencere.py, kayıt doğrulama, gün ritmi, /api/eylem (CSRF),
sabah/akşam ekranları, Günü anlat azaltılmış harekette liste. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import auth as authmod
from cfv_site import bicim, gunritmi, kayit, kokpit, oneri, pencere, server, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

KOK = Path(__file__).resolve().parents[1]
STATIC = KOK / "src" / "site" / "cfv_site" / "static"
SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)
PW = "test-sifresi-uzun-ve-sentetik-456"


def N(s: str) -> str:
    return s.replace("\u00a0", " ")


def an(h, m=0, g=dt.date(2026, 12, 5)):
    return dt.datetime.combine(g, dt.time(h, m), DEFAULT_TZ)


@pytest.fixture
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    monkeypatch.setenv("CFV_SITE_KAYIT", str(tmp_path / "g"))
    return tmp_path


# ------------------------------------------------------------------------------------------- öneri kuralları
def test_kural1_elle_blok():
    assert oneri.kural1(None) is None
    o = oneri.kural1({"ad": "Ders", "gecen": 32, "dk": 25})
    assert N(o["cumle"]) == "Ders bloğu 32 dk'dır sürüyor" and o["butonlar"][0]["eylem"] == "blok_bitti"
    o = oneri.kural1({"ad": "Odak", "gecen": 10, "dk": 25})
    assert "hedef 25 dk" in N(o["cumle"])
    # sırada her şeyden önce
    assert oneri.sec(12.5, [], {"acik": True, "daginik": 15}, elle_blok={"ad": "Ders", "gecen": 5, "dk": 25})["kural"] == 1


def test_kural2_mola_ev_gunu_okulda_yok():
    o = oneri.kural2(12.5, "ev hafta içi", "ev", [], 34)
    assert N(o["cumle"]) == "Öğle molası 34 dk · hedef 40 dk" and not o["amber"]
    assert oneri.kural2(12.5, "ev hafta içi", "ev", [], 41)["amber"]
    assert oneri.kural2(12.5, "ev hafta içi", "ev", [], 41, uzat=10)["hedef"] == 50
    assert oneri.kural2(12.5, "okul günü", "ev", [], 34) is None             # okul gününde tetiklenmez
    assert oneri.kural2(12.5, "ev hafta içi", "okul", [], 34) is None
    assert oneri.kural2(10.0, "ev hafta içi", "ev", [], 34) is None          # öğle penceresi dışı
    assert oneri.kural2(12.5, "ev hafta içi", "ev", [{"a": 12, "b": 13, "ad": "Toplantı"}], 34) is None
    assert oneri.kural2(12.5, "ev hafta içi", "ev", [], 15) is None          # < 20 dk boşta
    assert oneri.kural2(12.5, "ev hafta içi", "ev", [], 34, dondu=True) is None
    # veri eski olsa da mola önce gelir (PC boşta = veri yok)
    assert oneri.sec(12.5, [], None, tip="hafta sonu", yer="ev", bosta_dk=30, veri_eski=True, son_veri=12.0)["kural"] == 2


def test_kural0_veri_eski():
    o = oneri.sec(16.0, [], None, veri_eski=True, son_veri=15.0)
    assert o["kural"] == 0 and o["butonlar"][0]["eylem"] == "blok_bas"
    assert oneri.sec(16.0, [], None, veri_eski=False)["kural"] != 0


def test_kural3_plan_kaciyor():
    plan = [{"id": "p1", "a": 11.0, "b": 12.0, "kat": "Ders"}]
    yok = [None] * 5 + ["gelistirme"] * 15
    o = oneri.kural3(11.25, plan, yok)
    assert N(o["cumle"]) == "Plan: 11:00 Ders · 15 dk geçti"
    assert [b["eylem"] for b in o["butonlar"]] == ["plan_basladim", "plan_kaydir", "plan_atla"]
    assert oneri.kural3(11.1, plan, yok) is None                              # 15 dk gecikme dolmadı
    assert oneri.kural3(11.25, plan, ["belge"] * 20) is None                  # o işte
    assert oneri.kural3(11.25, plan, yok, basladim={"p1"}) is None
    assert oneri.kural3(11.25, plan, yok, atla={"p1"}) is None
    assert oneri.kural3(11.25, [{**plan[0], "kat": "Diğer"}], yok) is None   # Diğer: her iş sayılır


def test_kural4_daginik():
    d = {"acik": True, "daginik": 14, "dakikalar": "d" * 14 + "o" * 6}
    assert oneri.kural4(d)["cumle"] == "Son 20 dk'nın 14'ü dağınık"
    assert oneri.kural4(d, suren=5) is None
    assert oneri.kural4({**d, "daginik": 5}) is None
    assert [b["eylem"] for b in oneri.kural4(d)["butonlar"]] == ["blok_bas", "sayilir"]


def test_kural5_siradaki():
    o = oneri.kural5(12.2, [{"a": 13.0, "b": 14.0, "ad": "Toplantı"}])
    assert N(o["cumle"]) == "Sıradaki: 13:00 Toplantı · 48 dk sonra"
    assert oneri.kural5(11.0, [{"a": 13.0, "b": 14.0, "ad": "Toplantı"}]) is None
    o = oneri.kural5(10.5, [], [{"id": "p1", "a": 11.0, "b": 12.0, "kat": "Ders"}])
    assert N(o["cumle"]).startswith("Sıradaki: 11:00 Ders")
    assert oneri.kural5(10.5, [], [{"id": "p1", "a": 11.0, "b": 12.0, "kat": "Ders"}], atla={"p1"}) is None


def test_kural6_plan_yok():
    pen = [{"a": 10.5, "b": 12.0, "dk": 90}, {"a": 14.0, "b": 16.0, "dk": 120}, {"a": 20.0, "b": 22.0, "dk": 120}]
    o = oneri.kural6(None, pen)
    assert N(o["cumle"]) == "Plan yok · 3 pencere: 10:30, 14:00, 20:00"
    assert o["butonlar"][0]["eylem"] == "pencereleri_al"
    assert oneri.kural6([], pen) is None                                      # bilerek boş plan
    assert oneri.kural6(None, []) is None
    s = oneri.kural6(None, pen, sabah=True)
    assert [b["eylem"] for b in s["butonlar"]] == ["pencereleri_al", "plan_duzenle"]


def test_kural7_ustunde():
    pen = [{"a": 14.5, "b": 16.0, "dk": 90}]
    o = oneri.kural7("ustunde", 25, None, pen)
    assert N(o["cumle"]) == "Normalin 25 dk üstündesin · sonraki boş pencere 14:30"
    assert o["butonlar"][0] == {"ad": "Pencereyi al", "eylem": "pencere_al", "birincil": True, "a": 14.5, "b": 16.0}
    assert oneri.kural7("normalde", 25, None, pen) is None
    assert oneri.kural7("ustunde", 25, {"id": "x"}, pen) is None
    assert oneri.kural7("ustunde", 5, None, pen) is None


def test_kural8_bos_pencere():
    o = oneri.kural8(10.0, [], pencereler=[{"a": 14.5, "b": 16.0, "dk": 90}])
    assert N(o["cumle"]) == "Sıradaki boş pencere 14:30–16:00" and o["butonlar"][0]["eylem"] == "pencere_al"
    o = oneri.kural8(14.4, [], pencereler=[{"a": 14.5, "b": 16.0, "dk": 90}])
    assert N(o["cumle"]).startswith("Şimdi") and o["butonlar"][0]["eylem"] == "blok_bas"
    assert oneri.kural8(23.5, [], pencereler=[])["butonlar"] == []


# ------------------------------------------------------------------------------------------- pencere.py
def _gecmis(tip="ev hafta içi", saatler=(10, 11, 15, 16), n=10, gun=dt.date(2026, 12, 7)):
    out = []
    for k in range(1, n + 1):
        e = [0.0]
        for h in range(24):
            e.append(e[-1] + (40 if h in saatler else 0))
        out.append({"gun": (gun - dt.timedelta(days=k)).isoformat(), "tip": tip, "egri": e, "odak": e[-1]})
    return out


def test_pencere_odakli_saatler():
    g = dt.date(2026, 12, 7)
    pay = pencere.saat_payi(_gecmis(), g, "ev hafta içi")
    assert pay[10] == 1.0 and pay[13] == 0.0
    p = pencere.oner(9.0, [], pay, "ev hafta içi")
    assert [(x["a"], x["b"]) for x in p] == [(10.0, 12.0), (15.0, 17.0)]
    # takvim etkinliği pencereyi böler; 60 dk'dan kısa kalan atılır
    p = pencere.oner(9.0, [{"a": 10.5, "b": 11.5, "ad": "Toplantı"}], pay, "ev hafta içi")
    assert all(x["dk"] >= 60 for x in p) and (10.0, 12.0) not in [(x["a"], x["b"]) for x in p]


def test_pencere_okul_gunu_ve_gecmissiz():
    p = pencere.oner(7.0, [], None, "okul günü")
    assert all(x["a"] >= 17.5 or x["b"] <= 8.0 for x in p) and p
    p = pencere.oner(9.0, [], None, "ev hafta içi")
    assert p[0] == {"a": 9.0, "b": 11.0, "dk": 120, "skor": 0.0} and len(p) <= 3
    assert pencere.oner(6.0, [], None)[0]["a"] == 8.0                          # 08:00'den önce yok
    assert pencere.oner(9.0, [], None, kapali=[(9.0, 12.0)])[0]["a"] == 12.0  # plan blokları kapalı


# ------------------------------------------------------------------------------------------- kayıt
def test_kayit_beyaz_liste(kdir):
    with pytest.raises(ValueError):
        kayit.temizle({"tur": "bildirim"})                                    # istemci bildirim yazamaz
    with pytest.raises(ValueError):
        kayit.temizle({"tur": "serbest", "metin": "x"})
    o = kayit.temizle({"tur": "blok_bas", "dk": 25, "kat": "ders", "not": "gizli metin"})
    assert o == {"tur": "blok_bas", "dk": 25, "kat": "ders"}                  # bilinmeyen alan atılır
    assert kayit.temizle({"tur": "blok_bas", "kat": "Bir Başlık!"})["kat"] == "odak"
    with pytest.raises(ValueError):
        kayit.temizle({"tur": "soru", "id": "gun_nasil", "cevap": "harika"})
    with pytest.raises(ValueError):
        kayit.temizle({"tur": "tahmin", "dk": 5000})
    assert kayit.temizle({"tur": "tahmin", "dk": 247})["dk"] == 240


def test_kayit_durum_ve_ekle_yalniz(kdir):
    g = dt.date(2026, 12, 5)
    t0 = an(10).timestamp()
    kayit.olay(g, {"tur": "tahmin", "dk": 240}, True, ts=t0)
    kayit.olay(g, {"tur": "tahmin", "dk": 300}, True, ts=t0 + 60)             # ilk kilit geçerli
    kayit.olay(g, {"tur": "blok_bas", "dk": 25, "kat": "ders"}, True, ts=t0 + 120)
    kayit.olay(g, {"tur": "sayilir", "kat": "video"}, True, ts=t0 + 180)
    D = kayit.durum(g, True, t0 + 600)
    assert D["tahmin"]["dk"] == 240 and D["elle_blok"]["kat"] == "ders" and D["sayilir"] == ["video"]
    D = kayit.durum(g, True, t0 + 5 * 3600)                                    # 4 sa sonra kendiliğinden kapanır
    assert D["elle_blok"] is None and len(D["elle_bloklar"]) == 1
    kayit.plan_yaz(g, [{"a": 10.1, "b": 11.0, "kat": "Ders"}], True)
    kayit.plan_yaz(g, [], True)
    assert kayit.plan(g, True) == [] and kayit.plan_surum_sayisi(g, True) == 2
    with pytest.raises(ValueError):
        kayit.plan_yaz(g, [{"a": 10, "b": 10.1, "kat": "Ders"}], True)
    with pytest.raises(ValueError):
        kayit.olay("../../etc/x", {"tur": "mola_don"}, True)


def test_olcum_alanlari(kdir):
    o = kayit.olcum({"yol": "/gun/2026-12-04", "mod": "gun", "gorunur_ms": 1200, "katman": 2, "eylem": "blok_bas",
                     "ilk_eylem_ms": 800, "metin": "sızmamalı"}, True)
    assert set(o) == {"ts", "yol", "mod", "gorunur_ms", "katman", "eylem", "ilk_eylem_ms"} and o["yol"] == "/gun/g"
    with pytest.raises(ValueError):
        kayit.olcum({"yol": "https://x"}, True)


# ------------------------------------------------------------------------------------------- gün ritmi
def test_gunritmi():
    assert gunritmi.tahmin_acik(9.5, 20, None, False, True)
    assert not gunritmi.tahmin_acik(11.5, 20, None, False, True)
    assert not gunritmi.tahmin_acik(9.5, 75, None, False, True)
    assert not gunritmi.tahmin_acik(9.5, 20, {"dk": 240}, False, True)
    n = gunritmi.yirmi_nokta(150, 270)
    assert len(n) == 20 and n == sorted(n) and abs(sum(n) / 20 - 210) < 1
    assert gunritmi.gecer(210, n) == 10 and gunritmi.gecer(400, n) == 20
    bl = [{"a": 9.0, "b": 10.0, "dk": 60}, {"a": 10.1, "b": 11.6, "dk": 90}, {"a": 13.0, "b": 14.0, "dk": 60}]
    k = gunritmi.kapanis(bl, 21.0, [])
    assert k["iyi"]["metin"].startswith("En uzun blok 1 sa 30 dk (10:06)")
    assert k["kacan"]["ogle"] and k["kacan"]["metin"].startswith("Öğle arası")
    assert gunritmi.skor_hafta([("a", 240, 200, 250), ("b", 100, 200, 210), ("c", None, 1, 1)]) == (1, 1)


# ------------------------------------------------------------------------------------------- kokpit
def test_mola_sekme_ve_amber(kdir):
    K = kokpit.topla(an(13, 5), True)                                         # Cmt (hafta sonu, ev)
    assert K["oneri"]["kural"] == 2 and K["sekme"] == f"mola {K['mola']['mola']} · CFV"
    assert not K["uyarilar"] and 'data-mola="1"' in kokpit.sayfa(K, "n")
    K = kokpit.topla(an(13, 5, dt.date(2026, 12, 8)), True)                  # Salı = sentetik okul günü
    assert K["oneri"]["kural"] != 2


def test_elle_blok_eylem_sekme(kdir):
    simdi = an(15, 0)
    kokpit.eylem({"tur": "blok_bas", "dk": 25}, simdi, True)
    K = kokpit.topla(an(15, 20), True)
    assert K["oneri"]["kural"] == 1 and K["sekme"] == "● odak 20 · CFV"
    assert any(e.get("acik") for e in K["serit"]["elle"])
    kokpit.eylem({"tur": "blok_bitti"}, an(15, 20), True)
    K = kokpit.topla(an(15, 21), True)
    assert K["oneri"]["kural"] != 1 and K["serit"]["elle"][0]["b"] == pytest.approx(15 + 20 / 60, abs=.01)


def test_pencere_al_plana_yazar_ve_kural3(kdir):
    simdi = an(10, 10, dt.date(2026, 12, 7))                                   # Pzt, ev hafta içi
    K = kokpit.topla(simdi, True)
    assert K["oneri"]["kural"] in (4, 6) and K["pencereler"]
    kokpit.eylem({"tur": "pencereleri_al"}, simdi, True)
    pl = kayit.plan(simdi.date(), True)
    assert pl and all(p["kat"] == "Üretim" for p in pl)
    K = kokpit.topla(simdi, True)
    assert K["serit"]["plan"] and "plan-var" in kokpit.serit(K) and K["oneri"]["kural"] != 6
    # kaydır: yeni sürüm, blok 30 dk ileri
    bid = pl[0]["id"]
    kokpit.eylem({"tur": "plan_kaydir", "id": bid}, simdi, True)
    assert kayit.plan(simdi.date(), True)[0]["a"] == pl[0]["a"] + .5 and kayit.plan_surum_sayisi(simdi.date(), True) == 2
    with pytest.raises(ValueError):
        kokpit.eylem({"tur": "tahmin", "dk": 200}, an(12, 0), True)            # 11:00'den sonra tahmin yok


def test_sabah_tahmin_once_cita_sonra(kdir):
    simdi = an(9, 40, dt.date(2026, 12, 7))
    K = kokpit.topla(simdi, True)
    assert K["mod"] == "sabah" and K["tahmin_acik"] and K["durum_ad"].startswith("günaydın")
    h = kokpit.sayfa(K, "n")
    assert 'class="cita gizli"' in h and 'id="tahmin-k"' in h and 'value="240"' in h
    kokpit.eylem({"tur": "tahmin", "dk": 225}, simdi, True)
    K = kokpit.topla(an(9, 41, dt.date(2026, 12, 7)), True)
    h = kokpit.sayfa(K, "n")
    assert not K["tahmin_acik"] and 'class="cita"' in h and "Senin tahminin 3 sa 45 dk" in h


def test_aksam_kapanis_skor_sorular(kdir):
    g = dt.date(2026, 12, 7)
    kokpit.eylem({"tur": "tahmin", "dk": 240}, an(9, 0, g), True)
    K = kokpit.topla(an(21, 10, g), True)
    assert K["mod"] == "aksam" and K["durum_ad"].startswith("gün kapanıyor")
    assert K["skor"]["sen"] == 240 and K["skor"]["model"] == 210 and K["skor"]["gercek"] == K["odak"]
    h = kokpit.sayfa(K, "n")
    for s in ("Yarını kur", "Günü anlat", "Üç soru", "Gün nasıldı?", 'class="anlat-kartlar"', "En uzun blok"):
        assert s in h, s
    assert h.count('class="anlat-kart"') == 5
    kokpit.eylem({"tur": "soru", "id": "gun_nasil", "cevap": "4"}, an(21, 11, g), True)
    h = kokpit.sayfa(kokpit.topla(an(21, 12, g), True), "n")
    assert 'class="secenek secili" data-eylem="soru" data-id="gun_nasil" data-cevap="4"' in h
    kokpit.eylem({"tur": "yarina_ekle", "a": 10.0, "b": 12.0}, an(21, 12, g), True)
    assert kayit.plan(g + dt.timedelta(days=1), True)[0]["a"] == 10.0


def test_kapanmis_gun_benzer(kdir):
    K = kokpit.topla(an(14), True, gun=dt.date(2026, 12, 3))
    h = kokpit.sayfa(K, "n")
    assert len(K["benzer"]) == 3 and h.count("benzer gün") == 3 and "Üç soru" not in h and "Yarını kur" not in h


def test_askida_gun(kdir):
    simdi = an(15, 0)
    kokpit.eylem({"tur": "askiya", "acik": True}, simdi, True)
    K = kokpit.topla(simdi, True)
    assert K["durum"] == "askida" and "askida" in kokpit.serit(K) and "Askıdan çıkar" in kokpit.sayfa(K, "n")
    # askıdaki gün başka günlerin bandına girmez
    assert simdi.date().isoformat() in kayit.askida_gunler([simdi.date().isoformat()], True)


def test_yirmi_nokta_ve_emin_degil(kdir):
    K = kokpit.topla(an(14, 38), True)
    assert K["yirmi"] and 0 <= K["yirmi"]["gecer"] <= 20
    h = kokpit.model_html(K)
    assert h.count("<i") == 20 and "Modelin 20 gününden" in h
    K["gun_sonu"] = {**K["gun_sonu"], "emin_degil": True}
    K["yirmi"] = None
    assert "Modelin 20 gününden" not in kokpit.model_html(K)


def test_gunu_anlat_azaltilmis_harekette_liste():
    """Kapanış kartları azaltılmış harekette liste: yatay kaydırma yalnız mobil + no-preference medyasında."""
    css = (STATIC / "kokpit.css").read_text()
    m = re.search(r"@media \(max-width:599px\) and \(prefers-reduced-motion:no-preference\)\{(.*?)\n\}", css, re.S)
    assert m and "scroll-snap-type" in m.group(1)
    assert css.count("scroll-snap-type") == 1                                  # başka yerde (varsayılan) yok
    assert re.search(r"\.anlat-kartlar\{[^}]*display:grid", css)


# ------------------------------------------------------------------------------------------- HTTP: eylem + CSRF
@pytest.fixture
def sunucu(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    synth.generate(tmp_path / "cfv.sqlite", scale=0.2, seed=3)
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    app = server.App(Store(tmp_path / "cfv.sqlite", Decisions(tmp_path / "dec.sqlite"), require_synthetic=True), a)
    monkeypatch.setattr(server, "simdi_al", lambda: an(15, 0, dt.date(2026, 12, 7)))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    port = httpd.server_address[1]
    app.origins = {f"http://127.0.0.1:{port}"}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    tok = a.login("127.0.0.1", PW)
    yield port, f"{authmod.COOKIE}={tok}"
    httpd.shutdown()


def istek(port, yontem, yol, govde=None, h=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request(yontem, yol, body=json.dumps(govde) if govde is not None else None, headers=h or {})
    r = c.getresponse()
    b = r.read()
    c.close()
    return r, b


def test_eylem_csrf_ve_kayit(sunucu):
    port, cerez = sunucu
    org = f"http://127.0.0.1:{port}"
    J = {"Cookie": cerez, "Content-Type": "application/json"}
    assert istek(port, "POST", "/api/eylem", {"tur": "blok_bas"}, J)[0].status == 403            # Origin yok
    assert istek(port, "POST", "/api/eylem", {"tur": "blok_bas"}, {**J, "Origin": "https://kotu.test"})[0].status == 403
    assert istek(port, "POST", "/api/eylem", {"tur": "blok_bas"},
                 {"Content-Type": "application/json", "Origin": org})[0].status == 401           # oturum yok
    r, b = istek(port, "POST", "/api/eylem", {"tur": "blok_bas", "dk": 25}, {**J, "Origin": org})
    assert r.status == 200 and json.loads(b)["ok"]
    r, b = istek(port, "POST", "/api/eylem", {"tur": "bildirim"}, {**J, "Origin": org})
    assert r.status == 400
    r, b = istek(port, "GET", "/api/kokpit", None, {"Cookie": cerez})
    assert json.loads(b)["v"]["sekme"].startswith("● odak")                                      # önbellek tazelendi
    r, _ = istek(port, "POST", "/api/olay", {"yol": "/", "mod": "gun", "gorunur_ms": 900}, {**J, "Origin": org})
    assert r.status == 204
    r, _ = istek(port, "POST", "/api/sessiz", {"dk": 60}, {**J, "Origin": org})
    assert r.status == 200
    # plan sayfası + kaydet
    r, b = istek(port, "GET", "/gun/yarin", None, {"Cookie": cerez})
    assert r.status == 200 and "Yarın" in b.decode()
    assert istek(port, "GET", "/plan/2026-12-01", None, {"Cookie": cerez})[0].status == 303
    r, b = istek(port, "POST", "/api/plan", {"g": "2026-12-08", "bloklar": [{"a": 10, "b": 11, "kat": "Ders"}]},
                 {**J, "Origin": org})
    assert r.status == 200 and json.loads(b)["ok"]
    r, b = istek(port, "POST", "/api/plan", {"g": "2026-12-01", "bloklar": []}, {**J, "Origin": org})
    assert r.status == 400


@pytest.mark.parametrize("yol", ["/", "/api/kokpit", "/gun/yarin", "/plan/2026-12-07", "/gun/2026-12-06"])
def test_saglik_taramasi_faz2(sunucu, yol):
    port, cerez = sunucu
    r, b = istek(port, "GET", yol, None, {"Cookie": cerez})
    assert r.status == 200
    metin = re.sub(r'href="/saglik"|>Sağlık<', "", b.decode())
    assert not SAGLIK.search(metin), yol


# ------------------------------------------------------------------------------------------- bildirim
def test_bildirim_sinirlari(kdir):
    from cfv_site import bildirim
    simdi = an(13, 0)
    K = {"bugun": True, "odak": 135, "mola": {"mola": 46, "hedef": 40}}
    D = {"sessiz_bit": None, "mola_uzat": 0, "bildirimler": []}
    assert bildirim.karar(K, D, simdi) == "Öğle molası 46 dk · hedef 40 dk · bugün 2 sa 15 dk"
    assert bildirim.karar({**K, "mola": {"mola": 44, "hedef": 40}}, D, simdi) is None        # 45'ten önce yok
    assert bildirim.karar(K, {**D, "mola_uzat": 10}, simdi) is None                         # 10 dk daha
    assert bildirim.karar(K, {**D, "sessiz_bit": 1.0}, simdi) is None
    assert bildirim.karar(K, {**D, "bildirimler": [{"ts": simdi.timestamp() - 60}]}, simdi) is None   # mola başına 1
    assert bildirim.karar(K, {**D, "bildirimler": [{"ts": 0}] * 3}, simdi) is None           # günde ≤ 3
    assert bildirim.karar(K, D, an(23, 45)) is None                                          # sessiz saat
    giden = []
    r = bildirim.bir_tur(lambda s: K, simdi, gonder_fn=lambda m: giden.append(m) or True)
    assert r and giden and kayit.durum(simdi.date(), False)["bildirimler"][0]["neden"] == "mola"
    assert bildirim.bir_tur(lambda s: K, an(13, 1), gonder_fn=lambda m: giden.append(m) or True) is None
    assert bildirim.bir_tur(lambda s: K, an(9, 0), gonder_fn=lambda m: True) is None         # pencere dışı


def test_tahmin_ucu_odak_60_sonrasi_kapali(kdir):
    simdi = an(10, 50, dt.date(2026, 12, 6))                    # sentetik: 10:50'de odak ≥ 60
    assert not kokpit.topla(simdi, True)["tahmin_acik"]
    with pytest.raises(ValueError):
        kokpit.eylem({"tur": "tahmin", "dk": 200}, simdi, True)
    assert kayit.durum(simdi.date(), True)["tahmin"] is None


def test_yarina_yarinin_takvimine_bakar(kdir, monkeypatch):
    simdi = an(21, 10, dt.date(2026, 12, 7))
    once = kokpit.topla(simdi, True)["yarina"]
    assert once
    asil = kokpit._ham_sentetik

    def takvimli(*a, **k):
        H = asil(*a, **k)
        H["etkinlikler_yarin"] = [{"a": once["a"] - 1, "b": once["b"] + .5, "ad": "Etkinlik"}]
        return H
    monkeypatch.setattr(kokpit, "_ham_sentetik", takvimli)
    sonra = kokpit.topla(simdi, True)["yarina"]
    assert sonra and sonra["a"] >= once["b"] + .5                  # dolu saat önerilmez


def test_gun_sonu_gercegin_altina_dusmez_ve_etiketler(kdir):
    for g in range(1, 12):
        for h in (9, 13, 17, 21):
            K = kokpit.topla(an(h, 10, dt.date(2026, 12, g)), True)
            gs = K["gun_sonu"]
            if gs and K["odak"] is not None:
                assert gs["lo"] >= K["odak"] and gs["nokta"] >= K["odak"], (g, h, gs, K["odak"])
                if K.get("yirmi"):
                    assert K["yirmi"]["gidis"] == gs["nokta"]            # 20 nokta ▲ = bullet "gidişle"
                M = K["model"]
                assert abs(M["gidis"][0][0] - K["t"]) < 1e-2 and M["gidis"][0][1] == K["odak"]
    K = kokpit.topla(an(21, 10, dt.date(2026, 12, 7)), True)
    h = N(kokpit.sayfa(K, "n"))
    assert "Model gün sonu" not in h and "Şimdiki gidişle gün sonu" in h and "sabah tahmini" in h
    assert "gün sonu ≈" in h and "şimdiki gidiş ≈" in h and "model ≈" not in h
    assert 'class="m-model m-gidis"' in h


def test_son_blok_net_odak():
    assert N(kokpit._bilgi([{"a": 9.0, "b": 9 + 40 / 60, "dk": 30}], None, None, 12.0, False)).endswith("· 30 dk odak")


def test_takvim_tum_gun_baskasinin_musait_sayilmaz(tmp_path, monkeypatch):
    """Yarın 06–24 dolu görünmesin: tüm gün, başkasının (yalnız okunur) takvimi ve 'müsait' etkinlik meşgul saymaz."""
    import json as _j
    import sqlite3 as _sq
    from contextlib import contextmanager
    raw = tmp_path / "raw" / "google-calendar"
    raw.mkdir(parents=True)
    raw.joinpath("events.json").write_text(_j.dumps({
        "calendars": [{"id": "ben@ornek", "accessRole": "owner"}, {"id": "arkadas@ornek", "accessRole": "reader"}],
        "events": [{"CalendarID": "ben@ornek", "id": "musait1", "transparency": "transparent"},
                   {"CalendarID": "ben@ornek", "id": "tekrar", "transparency": "transparent"},
                   {"CalendarID": "ben@ornek", "id": "uyan1", "extendedProperties": {"private": {"cfv": "uyanis"}}}]}),
        encoding="utf-8")
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    db = _sq.connect(":memory:")
    db.execute("CREATE TABLE event (kind, local_date, title, start_utc, end_utc, external_id, payload)")
    g = "2026-12-06"
    def ekle(a, b, cal, eid, **p):
        db.execute("INSERT INTO event VALUES ('calendar', ?, 'X', ?, ?, ?, ?)",
                   (g, a, b, f"{cal}/{eid}", _j.dumps({"calendar": cal, "all_day": False, **p})))
    ekle("2026-12-06T03:00:00Z", "2026-12-06T03:30:00Z", "ben@ornek", "sayilir")          # 06:00–06:30 yerel
    ekle("2026-12-05T21:00:00Z", "2026-12-06T21:00:00Z", "ben@ornek", "tumgun", all_day=True)
    ekle("2026-12-06T05:30:00Z", "2026-12-06T15:00:00Z", "arkadas@ornek", "uzun")         # başkasının takvimi
    ekle("2026-12-06T16:00:00Z", "2026-12-06T17:00:00Z", "ben@ornek", "musait1")
    ekle("2026-12-06T17:00:00Z", "2026-12-06T18:00:00Z", "ben@ornek", "tekrar_20261206T170000Z")  # tekrarlayanın örneği
    ekle("2026-12-06T18:00:00Z", "2026-12-06T19:00:00Z", "ben@ornek", "ht", event_type="workingLocation")
    ekle("2026-12-06T19:00:00Z", "2026-12-06T19:15:00Z", "ben@ornek", "uyan1")           # cfv=uyanis, şeffaf değil

    class S:
        @contextmanager
        def conn(self):
            yield db
    kokpit._TAKVIM_META["anahtar"] = None
    neden = []
    E = kokpit.takvim_bugun(S(), dt.date(2026, 12, 6), neden)
    assert [(e["a"], e["b"]) for e in E] == [(6.0, 6.5)]
    assert sorted(n for *_, n in neden) == ["baskasinin", "hatirlatici", "musait", "musait", "musait", "tum_gun"]
    assert "X" not in repr(neden)                                    # tanı çıktısında başlık yok
    w = pencere.oner(6.0, E)
    assert w and w[0]["a"] < 10


def test_takvim_payload_alanlari_once_events_json_okunmaz(tmp_path, monkeypatch):
    """cfv-calendar ingest'i access_role/transparency/event_type yazınca ham events.json hiç açılmaz; payload karar verir."""
    import json as _j
    import sqlite3 as _sq
    from contextlib import contextmanager
    monkeypatch.setenv("CFV_DATA", str(tmp_path))                     # events.json yok: okunursa da boş meta
    okundu = []
    monkeypatch.setattr(kokpit, "takvim_meta", lambda *a, **k: okundu.append(1) or (frozenset(), frozenset()))
    db = _sq.connect(":memory:")
    db.execute("CREATE TABLE event (kind, local_date, title, start_utc, end_utc, external_id, payload)")
    g = "2026-12-06"
    def ekle(a, b, cal, eid, rol="owner", sef="opaque", tip="default"):
        db.execute("INSERT INTO event VALUES ('calendar', ?, 'X', ?, ?, ?, ?)",
                   (g, a, b, f"{cal}/{eid}", _j.dumps({"calendar": cal, "all_day": False, "access_role": rol,
                                                       "transparency": sef, "event_type": tip})))
    ekle("2026-12-06T03:00:00Z", "2026-12-06T03:30:00Z", "ben@ornek", "sayilir")
    ekle("2026-12-06T05:30:00Z", "2026-12-06T15:00:00Z", "arkadas@ornek", "uzun", rol="reader")
    ekle("2026-12-06T16:00:00Z", "2026-12-06T17:00:00Z", "ben@ornek", "acik", sef="transparent")
    ekle("2026-12-06T18:00:00Z", "2026-12-06T19:00:00Z", "ben@ornek", "dogum", tip="birthday")

    class S:
        @contextmanager
        def conn(self):
            yield db
    neden = []
    E = kokpit.takvim_bugun(S(), dt.date(2026, 12, 6), neden)
    assert [(e["a"], e["b"]) for e in E] == [(6.0, 6.5)]
    assert sorted(n for *_, n in neden) == ["baskasinin", "hatirlatici", "musait"]
    assert okundu == []
    # payload'da alan yoksa (eski ingest) yine events.json'a düşülür
    db.execute("INSERT INTO event VALUES ('calendar', ?, 'X', '2026-12-06T10:00:00Z', '2026-12-06T10:30:00Z', "
               "'ben@ornek/eski', ?)", (g, _j.dumps({"calendar": "ben@ornek", "all_day": False})))
    kokpit.takvim_bugun(S(), dt.date(2026, 12, 6), [])
    assert okundu == [1]


# ------------------------------------------------------------------------------------------- Faz 2.5: sadelik
def _ilk_katman(h: str) -> str:
    """Alttan sayfalar (dialog) ikinci katman: ilk ekranda görünen = <main> eksi dialoglar."""
    m = re.search(r"<main.*?</main>", h, re.S).group(0)
    return re.sub(r"<dialog.*?</dialog>", "", m, flags=re.S)


@pytest.mark.parametrize("saat,bolge", [((15, 10), 3), ((9, 40), 3), ((21, 10), 4)])
def test_bugun_bolge_sayisi(kdir, saat, bolge):
    K = kokpit.topla(an(*saat, dt.date(2026, 12, 10)), True)
    ilk = _ilk_katman(kokpit.sayfa(K, "n"))
    assert ilk.count("<section") == bolge, K["mod"]
    for kalkan in ("Sıradaki</p>", "Model vs Ben", "bloğa dokun", "sürüyor</span>", 'id="simdi-cip"', 'class="kart'):
        assert kalkan not in ilk, kalkan


def test_gun_sonu_ilk_ekranda_tek_yerde(kdir):
    for g in range(7, 12):
        for h in (11, 15, 21):
            K = kokpit.topla(an(h, 10, dt.date(2026, 12, g)), True)
            if not (K["gun_sonu"] and not K["gun_sonu"].get("emin_degil")):
                continue
            ilk = N(re.sub(r"<[^>]+>", " ", _ilk_katman(kokpit.sayfa(K, "n"))))
            assert ilk.count("gün sonu") == 1 and "gidişle" not in ilk, (g, h)
            assert 'class="bullet-centik"' in kokpit.bullet(K)


def test_ornek_veri_tek_cip_ve_tarih_menusu(kdir):
    h = kokpit.sayfa(kokpit.topla(an(15, 10, dt.date(2026, 12, 10)), True), "n")
    assert h.count("Örnek veri") == 1
    menu = re.search(r'<div class="menu" role="menu">(.*?)</div>', h, re.S).group(1)
    assert "1 sa sessiz" in menu and "Günü askıya al" in menu and "Nasıl okunur" in menu
    assert "1 sa sessiz" not in _ilk_katman(h)


def test_kivilcim_tablosu_dort_satir_ve_sonra(kdir):
    K = kokpit.topla(an(15, 10, dt.date(2026, 12, 10)), True)
    t = kokpit.tablo_html(K)
    ad = re.findall(r'<span class="t-ad">([^<]+)', t)
    assert ad == ["Dün", "Bu hafta", "Model", "Ders"]
    assert 'data-ac="sayfa-model"' in t and 'href="/hafta"' in t
    HC = K["hafta_cubuk"]                                        # değer = çizilen çubukların ortalaması
    tam = [x["odak"] for x in HC["gunler"] if x["tur"] == "gecti" and x["odak"] is not None]
    assert HC["ort"] == round(sum(tam) / len(tam)) and N(f"ort {bicim.sure(HC['ort'])}") in N(t)
    s = N(kokpit.sonra_html(K))
    assert s.startswith("<b>Sonra</b>") and s.count("·") <= 2
    Kp = kokpit.topla(an(15, 10, dt.date(2026, 12, 7)), True)    # Pazartesi: geçen hafta
    assert Kp["hafta_cubuk"]["ad"] == "Geçen hafta" and Kp["hafta_cubuk"]["n"] > 0
