"""Faz 3 (arayüz): Hafta. Bütçe satırı = başlık, yarım haftada büyütme yok, hareket ara değeri, başlık = grafik
(rapor.py), deneyler, hakem, sütun beyaz listesi, HTTP. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import http.client
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import auth as authmod
from cfv_site import hafta, rapor, server, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

KOK = Path(__file__).resolve().parents[1]
STATIC = KOK / "src" / "site" / "cfv_site" / "static"
SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)
PW = "test-sifresi-uzun-ve-sentetik-789"


def an(g: dt.date, h=14, m=0):
    return dt.datetime.combine(g, dt.time(h, m), DEFAULT_TZ)


@pytest.fixture(autouse=True)
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    monkeypatch.setenv("CFV_HAKEM", str(tmp_path / "hakem"))
    return tmp_path


GUNLER = [dt.date(2026, 12, 5), dt.date(2026, 12, 7), dt.date(2026, 12, 10), dt.date(2026, 12, 20),
          dt.date(2026, 11, 12), dt.date(2026, 10, 4)]


@pytest.mark.parametrize("g", GUNLER)
def test_baslik_grafik_tutar(g):
    W = hafta.topla(an(g), True)
    h = hafta.sayfa(W)
    assert rapor.hafta(W, h) == []
    assert len(W["butce"]["satirlar"]) <= 5
    assert not SAGLIK.search(h)


def test_butce_satir_sayisi_baslikla_tutar_ve_bozulunca_yakalanir():
    W = hafta.topla(an(dt.date(2026, 12, 5)), True)
    h = hafta.sayfa(W)
    assert W["butce"]["baslik"].startswith(f"{len(W['butce']['satirlar'])} kalem")
    bozuk = h.replace('id="butce-baslik">5 kalem', 'id="butce-baslik">4 kalem')
    assert any("kalem" in x for x in rapor.hafta(W, bozuk))
    bozuk2 = re.sub(r'(class="m-odak" data-t1=")(\d+)', lambda m: m.group(1) + str(int(m.group(2)) + 30), h, count=1)
    assert any("7 gün" in x for x in rapor.hafta(W, bozuk2))


def test_yarim_haftada_sayi_buyutulmez():
    g = dt.date(2026, 12, 9)                                   # Çarşamba: hafta yarım
    W = hafta.topla(an(g), True)
    z = hafta.Sentetik().zihin(g)
    pzt = dt.date(2026, 12, 7)
    gun = [(pzt + dt.timedelta(days=i)).isoformat() for i in range(3)]
    ders = sum(z[x]["ders_dk"] for x in gun if x in z) / 60
    s = next(x for x in W["butce"]["satirlar"] if x["kod"] == "ders")
    assert s["deger"] == pytest.approx(round(ders, 2))           # ham toplam, ×7/n yok
    assert W["gun_metin"] == "3/7 gün" and "3/7 gün" in hafta.sayfa(W)
    assert W["boyle"] and W["boyle"].startswith("Böyle giderse")


def _bezier(x1, y1, x2, y2, t):
    """CSS cubic-bezier: x(u) = t'yi çöz, y(u)'yu dön."""
    def bx(u):
        return 3 * x1 * u * (1 - u) ** 2 + 3 * x2 * u * u * (1 - u) + u ** 3

    def by(u):
        return 3 * y1 * u * (1 - u) ** 2 + 3 * y2 * u * u * (1 - u) + u ** 3
    lo, hi = 0.0, 1.0
    for _ in range(60):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if bx(m) < t else (lo, m)
    return by((lo + hi) / 2)


def test_hareket_300ms_ara_deger_gecen_ile_bu_hafta_arasinda():
    tok = (STATIC / "tokens.css").read_text(encoding="utf-8")
    css = (STATIC / "hafta.css").read_text(encoding="utf-8")
    assert re.search(r"\.b-dolgu\{animation:b-kay var\(--d-gecis\) var\(--e-inout\)", css)
    assert "@keyframes b-kay{from{transform:scaleX(var(--s0))}to{transform:scaleX(var(--s))}}" in css
    sure = int(re.search(r"--d-gecis:(\d+)ms", tok).group(1))
    x1, y1, x2, y2 = map(float, re.search(r"--e-inout:cubic-bezier\(([^)]+)\)", tok).group(1).split(","))
    W = hafta.topla(an(dt.date(2026, 12, 10)), True)
    h = hafta.sayfa(W)
    say = 0
    for s0, s in re.findall(r'--s0:([\d.]+);--s:([\d.]+)', h):
        s0, s = float(s0), float(s)
        p = _bezier(x1, y1, x2, y2, 300 / sure)
        ara = s0 + (s - s0) * p
        assert min(s0, s) - 1e-9 <= ara <= max(s0, s) + 1e-9
        assert 0 < p < 1
        say += 1
    assert say >= 4
    assert "prefers-reduced-motion:no-preference" in css      # azaltılmış harekette kayma yok


def test_deneyler_ve_guc():
    W = hafta.topla(an(dt.date(2026, 12, 12)), True)
    D = {d["kod"]: d for d in W["deneyler"]}
    assert set(D) == {"yol", "ogle", "ders"}
    assert D["ogle"]["olculen"] >= 3 and D["ogle"]["tuttu"] <= D["ogle"]["olculen"]
    assert D["ogle"]["guc"] and "dk'dan küçük fark görülemez" in D["ogle"]["not"].replace(" ", " ")
    assert D["yol"]["olculen"] == 0 and "bağlı değil" in D["yol"]["not"]
    assert D["ogle"]["sonuc"] == "Sonuç 18 Ara sabahı"
    W2 = hafta.topla(an(dt.date(2026, 12, 20)), True)
    assert all(d["sonuc"] == "açık" for d in W2["deneyler"])


def test_ogle_molasi_olmayan_pc_gunu_tuttu(tmp_path, monkeypatch):
    (tmp_path / "verim").mkdir()
    (tmp_path / "verim" / "mola.tsv").write_text(
        "tarih\tyer\tbasla\tbitis\tdk\tdilim\n2026-12-04\t?\t09:00\t09:20\t20\t08-12\n"
        "2026-12-07\t?\t12:30\t13:40\t70\t12-15\n", encoding="utf-8")
    monkeypatch.setattr(hafta, "CFV", tmp_path)
    o = hafta.Kaynak().ogle()
    assert o == {"2026-12-04": 0.0, "2026-12-07": 70.0}


def test_zihin_yalniz_beyaz_liste(tmp_path, monkeypatch):
    (tmp_path / "zihin").mkdir()
    bas = "tarih\tyer\ttoplam_dk\tders_dk\togrenme_dk\toperasyon_dk\treview_dk\tburokrasi_dk\ttemalar\ttop3_agent\tnot"
    (tmp_path / "zihin" / "gunluk.tsv").write_text(
        bas + "\n2026-12-01\tEV\t100\t30\t10\t20\t25\t5\tGIZLI-TEMA\tgizli-agent\tGIZLI-NOT\n", encoding="utf-8")
    monkeypatch.setattr(hafta, "CFV", tmp_path)
    z = hafta.Kaynak().zihin()
    assert set(z["2026-12-01"]) == set(hafta.BUTCE_SUTUN)
    assert "GIZLI" not in repr(z) and "gizli" not in repr(z)


def test_hakem_dosyasi_ilk_uc_satir(kdir, monkeypatch):
    assert hafta.Sentetik().hakem("2026-W48") is None          # örnek kip gerçek hakem metnini asla okumaz
    monkeypatch.setattr(hafta.Sentetik, "hakem", hafta.Kaynak.hakem)
    (kdir / "hakem").mkdir()
    (kdir / "hakem" / "2026-W48.md").write_text("# Odak normalde, ders hedefin altında.\n\n- İkinci satır.\n"
                                                "Üçüncü satır.\nDördüncü satır gösterilmez.\n", encoding="utf-8")
    W = hafta.topla(an(dt.date(2026, 12, 5)), True, hafta="2026-W48")
    assert W["hakem"]["durum"] == "yazildi"
    assert W["hakem"]["satirlar"] == ["Odak normalde, ders hedefin altında.", "İkinci satır.", "Üçüncü satır."]
    h = hafta.sayfa(W)
    assert "Dördüncü" not in h and "Odak normalde" in h and not W["acik"] and W["boyle"] is None
    W = hafta.topla(an(dt.date(2026, 12, 5)), True)
    assert W["hakem"]["durum"] == "acik" and "henüz kapanmadı" in W["hakem"]["satirlar"][0]


def test_hafta_etiketi():
    b = dt.date(2026, 12, 5)
    assert hafta.hafta_pzt(None, b) == dt.date(2026, 11, 30)
    assert hafta.hafta_pzt("2026-W48", b) == dt.date(2026, 11, 23)
    for kotu in ("2026-W53", "2027-W01", "2026-W20", "x"):
        with pytest.raises(ValueError):
            hafta.hafta_pzt(kotu, b)
    W = hafta.topla(an(b), True)
    assert W["onceki"] == "2026-W48" and W["sonraki"] is None


def test_uzun_vade_iyi_donem():
    W = hafta.topla(an(dt.date(2026, 12, 5)), True)
    U = W["uzun"]
    assert U and U["iyi_ad"] == "Ekim" and U["iyi"] > 0 and len(U["son4"]) == 4
    assert "Ekim'e göre" in U["cumle"]
    h = hafta.sayfa(W)
    assert 'class="u-iyi"' in h and "iyi dönem (Ekim)" in h


@pytest.fixture
def sunucu(tmp_path, monkeypatch):
    synth.generate(tmp_path / "cfv.sqlite", scale=0.2, seed=3)
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    app = server.App(Store(tmp_path / "cfv.sqlite", Decisions(tmp_path / "dec.sqlite"), require_synthetic=True), a)
    monkeypatch.setattr(server, "simdi_al", lambda: an(dt.date(2026, 12, 9), 15))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    tok = a.login("127.0.0.1", PW)
    yield port, f"{authmod.COOKIE}={tok}"
    httpd.shutdown()


def _get(port, yol, cerez=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request("GET", yol, headers={"Cookie": cerez} if cerez else {})
    r = c.getresponse()
    b = r.read()
    c.close()
    return r, b


def test_http_hafta(sunucu):
    port, cerez = sunucu
    r, _ = _get(port, "/hafta")
    assert r.status in (302, 303, 401)                       # oturumsuz açılmaz
    r, b = _get(port, "/hafta", cerez)
    h = b.decode()
    assert r.status == 200 and "Hafta 50" in h and "3/7 gün" in h and 'id="butce-baslik"' in h
    assert "style-src-attr 'unsafe-inline'" in r.getheader("Content-Security-Policy")
    r, b = _get(port, "/hafta/2026-W49", cerez)
    assert r.status == 200 and "Hafta 49" in b.decode() and "7/7 gün" in b.decode()
    for kotu in ("/hafta/2027-W01", "/hafta/2026-W10"):
        r, _ = _get(port, kotu, cerez)
        assert r.status in (302, 303) and r.getheader("Location") == "/hafta"
