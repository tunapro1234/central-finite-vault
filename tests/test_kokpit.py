"""Faz 1 (arayüz): Bugün kokpiti, Türkçe biçim, öneri kuralları, kabuk, sağlık/hex taraması, Hanken ğ/ş/İ.
Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import json
import re
import shutil
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import auth as authmod
from cfv_site import bicim, kokpit, oneri, server, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

KOK = Path(__file__).resolve().parents[1]
STATIC = KOK / "src" / "site" / "cfv_site" / "static"
FIKSTUR = Path(__file__).parent / "fixtures" / "bicim-ornek.json"
PW = "test-sifresi-uzun-ve-sentetik-123"
SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)


def an(h, m=0, g=dt.date(2026, 12, 5)):
    return dt.datetime.combine(g, dt.time(h, m), DEFAULT_TZ)


# ------------------------------------------------------------------------------------------- biçim
def test_bicim_fikstur_python():
    F = json.loads(FIKSTUR.read_text(encoding="utf-8"))
    for fn, ornekler in F.items():
        for o in ornekler:
            assert getattr(bicim, fn)(*o["girdi"]) == o["cikti"], (fn, o)


@pytest.mark.skipif(not shutil.which("node"), reason="node yok")
def test_bicim_fikstur_js():
    betik = (f"import * as b from {json.dumps(str(STATIC / 'bicim.js'))};"
             f"import fs from 'fs';const F=JSON.parse(fs.readFileSync({json.dumps(str(FIKSTUR))},'utf8'));"
             "let hata=[];for(const [fn,os] of Object.entries(F))for(const o of os){const c=b[fn](...o.girdi);"
             "if(c!==o.cikti)hata.push([fn,o.girdi,c,o.cikti]);}console.log(JSON.stringify(hata));")
    p = subprocess.run(["node", "--input-type=module", "-e", betik], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == []


def test_bicim_kurallari():
    assert bicim.sure(72) == "1 sa 12 dk"            # NBSP
    assert bicim.fark(-61).startswith("−")                  # U+2212
    assert bicim.fark(4) == "aynı"
    assert bicim.tahmin(247) == "≈ 4 sa 5 dk"
    assert bicim.ek(40) == "40'a" and bicim.ek(50) == "50'ye"
    assert bicim.tarih(dt.date(2026, 12, 5)) == "Cmt 5 Ara"


# ------------------------------------------------------------------------------------------- öneri
def test_oneri_sirasi():
    etk = [{"a": 13.0, "b": 14.0, "ad": "Toplantı"}]
    d = {"acik": True, "daginik": 14, "odak": 6, "dakikalar": "d" * 14 + "o" * 6}
    assert oneri.sec(12.5, etk, d)["kural"] == 4
    o = oneri.sec(12.5, etk, None)
    assert o["kural"] == 5 and o["cumle"] == "Sıradaki: 13:00 Toplantı · 30 dk sonra"
    o = oneri.sec(10.0, etk, None)
    assert o["kural"] == 8 and o["cumle"].startswith("Şimdi")    # 10:00–13:00 boş
    assert oneri.kural4(d)["cumle"] == "Son 20 dk'nın 14'ü dağınık"
    assert oneri.kural4({"acik": True, "daginik": 9})["cumle"].endswith("9'u dağınık")
    assert oneri._iyelik(6) == "sı"
    assert oneri.kural4({"acik": False, "daginik": 20}) is None


def test_bos_pencereler():
    etk = [{"a": 13.0, "b": 14.0, "ad": "Toplantı"}, {"a": 15.0, "b": 15.5, "ad": "Mola"}]
    p = oneri.bos_pencereler(11.1, etk)
    assert [(x["a"], x["b"]) for x in p] == [(11.25, 13.0), (14.0, 15.0), (15.5, 24.0)]   # 14–15 = tam 60 dk
    p = oneri.bos_pencereler(11.1, etk, en_kisa=61 / 60)
    assert (14.0, 15.0) not in [(x["a"], x["b"]) for x in p]
    assert oneri.bos_pencereler(23.5, []) == []


# ------------------------------------------------------------------------------------------- normal bandı
def test_bant_ayni_tip_ve_az_ornek():
    g = dt.date(2026, 12, 5)
    E = [0.0] * 12 + [60.0] * 13
    gecmis = [{"gun": (g - dt.timedelta(days=k)).isoformat(), "tip": "hafta sonu" if k % 7 in (0, 1) else "ev hafta içi",
               "egri": [v * (1 + k / 50) for v in E]} for k in range(1, 57)]
    b = kokpit.bant(gecmis, g, "ev hafta içi", 13.0)
    assert b and not b["az_ornek"] and b["n"] >= 8 and b["lo"] <= b["hi"]
    b = kokpit.bant(gecmis, g, "okul günü", 13.0)         # bu tipten gün yok → 28 günün hepsi + not
    assert b["az_ornek"] and b["n"] == 28
    assert "az örnek" in kokpit.kiyas(50, b, "normalde")[0]


def test_durum_sozcukleri():
    b = {"lo": 60, "hi": 90}
    assert kokpit.durum_sec(100, b, 14, 9) == "ustunde"
    assert kokpit.durum_sec(70, b, 14, 9) == "normalde"
    assert kokpit.durum_sec(10, b, 14, 9) == "altinda"
    assert kokpit.durum_sec(10, b, 10.5, 9) == "baslangic"          # 11:00'den önce
    assert kokpit.durum_sec(10, b, 14, 13) == "baslangic"           # ilk etkinlikten sonra 90 dk
    assert kokpit.durum_sec(None, b, 9, None) == "baslangic"
    assert kokpit.durum_sec(None, b, 15, None) == "kayit_yok"


@pytest.mark.parametrize("h", [6, 8, 9, 10])
def test_sabah_cezasi_yok(h):
    """08:00 sentetik: 'altında', 'geride' ve '0 dk' çıkmaz (PLAN Faz 1 kabul)."""
    K = kokpit.topla(an(h), True)
    html = kokpit.sayfa(K, "n")
    metin = re.sub(r"<[^>]+>", " ", html)
    assert "altında" not in metin and "geride" not in metin and "gerisinde" not in metin
    assert not re.search(r"(?<![\d.])0 dk", K["kiyas"]) and K["durum"] == "baslangic"
    assert K["odak"] is None or K["odak"] > 0


def test_baslik_ve_grafik_ayni_sayi():
    """Başlık bulgudur, grafik kanıttır: hero sayısı = bullet dolgusu; karşılaştırma bandı = bullet bandı."""
    K = kokpit.topla(an(14, 38), True)
    html = kokpit.sayfa(K, "n")
    s = float(re.search(r'bullet-dolgu" style="--s:([\d.]+)"', html).group(1))
    assert abs(s * K["olcek"] - K["odak"]) < 0.5
    hero = re.search(r'id="sayi-ic">(.*?)</span><span class="suren', html).group(1)
    rakam = [int(x) for x in re.findall(r'data-v="(\d+)"', hero)]
    assert (rakam[0] * 60 + rakam[1] if len(rakam) == 2 else rakam[0]) == K["odak"]
    b = K["bant"]
    x = float(re.search(r'bullet-bant" style="--x:([\d.]+)%', html).group(1))
    assert abs(x / 100 * K["olcek"] - b["lo"]) < 0.5
    assert bicim.aralik(b["lo"], b["hi"]) in K["kiyas"]


def test_gecmis_gun_kapanmis():
    K = kokpit.topla(an(14), True, gun=dt.date(2026, 12, 3))
    assert not K["bugun"] and K["oneri"] is None and K["siradaki"] == [] and K["mod"] == "kapandi"
    with pytest.raises(ValueError):
        kokpit.topla(an(14), True, gun=dt.date(2026, 12, 6))


def test_sekme_basligi():
    K = kokpit.topla(an(14, 38), True)
    assert K["sekme"].endswith("CFV") and "14:38" in K["sekme"]
    K = kokpit.topla(an(21), True)
    assert re.fullmatch(r"\d+ sa( \d+)? · CFV|\d+ · CFV", K["sekme"])


# ------------------------------------------------------------------------------------------- HTTP
@pytest.fixture(scope="module")
def sunucu(tmp_path_factory):
    d = tmp_path_factory.mktemp("kokpit")
    synth.generate(d / "cfv.sqlite", scale=0.2, seed=3)
    a = authmod.Auth(d / "st")
    a.set_password(PW)
    app = server.App(Store(d / "cfv.sqlite", Decisions(d / "dec.sqlite"), require_synthetic=True), a)
    eski = server.simdi_al
    server.simdi_al = lambda: an(14, 38)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.auth.valid = lambda tok: True
    yield httpd.server_address[1]
    httpd.shutdown()
    server.simdi_al = eski


def al(port, yol, h=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request("GET", yol, headers=h or {})
    r = c.getresponse()
    b = r.read()
    c.close()
    return r, b


def test_api_kokpit_etag(sunucu):
    r, b = al(sunucu, "/api/kokpit")
    assert r.status == 200
    et = r.getheader("ETag")
    d = json.loads(b)
    assert d["v"]["odak"] is not None and set(d["parca"]) == {"bullet", "oneri", "serit", "siradaki", "model", "dun"}
    r2, b2 = al(sunucu, "/api/kokpit", {"If-None-Match": et})
    assert r2.status == 304 and b2 == b""
    r, b = al(sunucu, "/", )
    assert f'data-etag="{et.replace(chr(34), "&quot;")}"' in b.decode()      # sayfa ilk yoklamada 304 alır
    assert al(sunucu, "/api/kokpit?g=2999-01-01")[0].status == 404
    assert al(sunucu, "/gun/2999-01-01")[0].status == 303
    assert al(sunucu, "/gun/2026-12-05")[0].status == 303                    # bugün → /
    r, b = al(sunucu, "/gun/2026-12-04")
    assert r.status == 200 and b"mod-kapandi" in b
    r, b = al(sunucu, "/api/simdi")
    assert r.status == 200 and set(json.loads(b)) == {"simdi_kat", "suren"}


@pytest.mark.parametrize("yol", ["/", "/gun/2026-12-04", "/hafta", "/kesif", "/api/kokpit", "/api/simdi", "/zaman"])
def test_saglik_taramasi(sunucu, yol):
    """Sağlık verisi yalnız /saglik'te (PLAN kural): diğer yollarda sağlık alanı/sözcüğü yok."""
    r, b = al(sunucu, yol)
    assert r.status == 200
    metin = b.decode()
    metin = re.sub(r'href="/saglik"', "", metin)          # sekme bağlantısı + ikon serbest
    metin = re.sub(r">Sağlık<", "><", metin)
    assert not SAGLIK.search(re.sub(r"<script.*?</script>", "", metin, flags=re.S)), yol


def test_giris_sayfasi_turkce_beyaz(tmp_path):
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    app = server.App(Store(tmp_path / "x.sqlite", Decisions(tmp_path / "d.sqlite"), require_synthetic=True), a)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r, b = al(httpd.server_address[1], "/login")
        t = b.decode()
        assert r.status == 200 and "flash disk" not in t and "Şifre" in t and "/static/tokens.css" in t
        assert "<style" not in t and "style-src 'self'" in r.getheader("Content-Security-Policy")
        r, b = al(httpd.server_address[1], "/login?e=1")
        assert "Şifre yanlış" in b.decode()
    finally:
        httpd.shutdown()


# ------------------------------------------------------------------------------------------- statik denetim
def test_hex_yalniz_tokens():
    """Renk yalnız tokens.css'te: kabuk/kokpit dosyalarında hex renk yok."""
    hex_re = re.compile(r"#[0-9a-fA-F]{3,8}\b")
    dosyalar = [STATIC / n for n in ("temel.css", "kokpit.css", "hafta.css", "kokpit.js", "bicim.js", "style.css",
                                     "app.js", "saglik.css", "ozet.css", "plan.css", "plan.js")]
    dosyalar += [KOK / "src" / "site" / "cfv_site" / n for n in ("kokpit.py", "kabuk.py", "hafta.py", "oneri.py", "yarin.py", "gunritmi.py", "pencere.py", "rapor.py")]
    for p in dosyalar:
        if p.exists():
            bul = [m for m in hex_re.findall(p.read_text(encoding="utf-8")) if not m.startswith(("#b-", "#e"))]
            assert not bul, (p.name, bul[:5])


def test_hanken_turkce_harfler():
    pytest.importorskip("fontTools")
    pytest.importorskip("brotli")
    from fontTools.ttLib import TTFont
    kapsam = set()
    for n in ("hanken-grotesk-latin.woff2", "hanken-grotesk-latin-ext.woff2"):
        kapsam |= set(TTFont(STATIC / "font" / n).getBestCmap())
    for c in "ğĞşŞİıçÇöÖüÜ\u2212\u00a0":   # ≈ alt kümede yok, sistem yazı tipine düşer
        assert ord(c) in kapsam, c
    # tokens.css unicode-range'leri bu harfleri doğru dosyaya yönlendirir
    tok = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "U+0100-02BA" in tok and "U+0131" in tok and "U+2212" in tok


def test_kabuk_dort_sekme_ve_alt_cubuk():
    from cfv_site import kabuk
    h = kabuk.sayfa("x", "<main></main>", "hafta", gun="2026-12-05", bugun_mu=True, tazelik="14:38", taze=True)
    assert h.startswith("<!doctype html><html lang=\"tr\">")
    assert re.findall(r'class="sekme( etkin)?"[^>]*>([^<]+)<', h) == [("", "Bugün"), (" etkin", "Hafta"),
                                                                        ("", "Keşif"), ("", "Sağlık")]
    assert h.count('class="alt-sekme') == 4 and "Cmt 5 Ara" in h and "14:38" in h
    assert "http-equiv" not in kabuk.enjekte('<html><head><meta http-equiv="refresh" content="60"></head><body>x</body>')


def test_egri_bloklardan():
    from cfv_site import kokpit
    e = kokpit.egri_bloklardan([{"a": 9.0, "b": 10.0, "dk": 60}, {"a": 14.5, "b": 15.5, "dk": 30}])
    assert len(e) == 25 and e[9] == 0 and e[10] == 60 and e[15] == 75 and e[24] == 90
    assert all(e[i] <= e[i + 1] for i in range(24))


def _K(saat):
    import datetime as dt
    from cfv.timeutil import DEFAULT_TZ
    from cfv_site import kokpit
    h, m = saat
    simdi = dt.datetime.combine(dt.date.today(), dt.time(h, m), DEFAULT_TZ)
    return kokpit.topla(simdi, True, store=None, canli_d=None, gun=simdi.date())


def test_buyuk_sayi_serit_bloklari_toplami():
    """Başlık ile şerit aynı veriden: büyük sayı = şeritteki odak bloklarının toplamı (her saatte)."""
    for saat in ((10, 5), (11, 40), (14, 38), (17, 20), (21, 10)):
        K = _K(saat)
        if K["odak"] is None:
            continue
        assert K["odak"] == sum(b["dk"] for b in K["serit"]["bloklar"]), saat


def test_suren_seri_seritte_ve_dagnik_oneri_yok():
    """Süren iş serisi şimdi çizgisine kadar çizilir; süren seri varken 'dağınık' önerisi çıkmaz;
    son 20 dk kareleri süren seriyle aynı sınıflandırmadan (sondaki süren dakikalar odak)."""
    from cfv_site import kokpit
    gordu_suren = gordu_k4 = False
    for h in range(9, 23):
        for m in (5, 38):
            K = _K((h, m))
            dg = (K["oneri"] or {}).get("dakikalar") or ""
            if K["suren"]:
                gordu_suren = True
                assert (K["oneri"] or {}).get("kural") != 4, (h, m)
                assert 's-suren' in kokpit.serit(K)
                html = kokpit.serit(K)
                assert f'left:{100 * (K["t"] - 6) / 18:.2f}%' in html or 's-simdi' in html
            if (K["oneri"] or {}).get("kural") == 4:
                gordu_k4 = True
                assert not K["suren"] and dg.count("d") >= 8 and dg[-1] == "d"
    assert gordu_suren and gordu_k4


def test_kural4_suren_varken_yok():
    from cfv_site import oneri
    dg = {"acik": True, "daginik": 17, "odak": 0, "dakikalar": "d" * 17 + "nnn"}
    assert oneri.kural4(dg)["kural"] == 4
    assert oneri.kural4(dg, suren=14) is None
    assert oneri.kural4({**dg, "daginik": 3}) is None


def test_serit_animasyonsuz_model_kirpili():
    from pathlib import Path
    st = Path(__file__).resolve().parents[1] / "src/site/cfv_site/static"
    css = (st / "kokpit.css").read_text()
    assert "serit-dol" not in css and "seritDol" not in (st / "kokpit.js").read_text()
    assert ".model-svg{width:100%;height:100%;overflow:hidden" in css
