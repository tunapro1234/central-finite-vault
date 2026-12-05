"""'Böyle devam edersen' sayfası testleri — tamamen SENTETİK veri."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import gidis as gd

GIZLI = "GIZLI-TEMA-METNI-xyz"
BUGUN = dt.date(2030, 3, 1)


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    wt = tmp_path / "data" / "processed" / "worktrack"
    wt.mkdir(parents=True)
    gunler = [BUGUN - dt.timedelta(days=k) for k in range(1, 41)]
    kat, gun, hafta = ["gun\tkategori\tdk"], [
        "gun\taktif_dk\tilk\tson\toturum\tgecis\todak_blok\todak_dk\tworkmode_dk\tgece_dk\tdagitici_dk\tuzun_tek_pencere_dk\ten_cok"], {}
    for i, g in enumerate(sorted(gunler)):
        d = g.isoformat()
        for k, v in (("agent", 200), ("terminal", 40), ("video", 60), ("iletisim", 30), ("cad-3d", 10)):
            kat.append(f"{d}\t{k}\t{v}")
        gun.append(f"{d}\t400\t09:00\t22:00\t3\t100\t3\t{150 + (i % 7) * 20}\t0\t0\t60\t0\tx")
        y, w, _ = g.isocalendar()
        hafta.setdefault(f"{y}-W{w:02d}", 0)
        hafta[f"{y}-W{w:02d}"] += 1
    # seyrek bir eski hafta: tek gün, 20 dk sosyal → grafikten çıkmalı
    kat.append("2029-12-03\tsosyal\t20")
    h = ["hafta\tkategori\tdk\tpay"]
    for w, n in hafta.items():
        for k, v in (("agent", 200), ("terminal", 40), ("video", 60), ("iletisim", 30), ("cad-3d", 10)):
            h.append(f"{w}\t{k}\t{v * n}\t0")
    h.append("2029-W49\tsosyal\t20\t1")
    (wt / "kategori_gunluk.tsv").write_text("\n".join(kat) + "\n")
    (wt / "gunluk.tsv").write_text("\n".join(gun) + "\n")
    (wt / "haftalik.tsv").write_text("\n".join(h) + "\n")
    z = tmp_path / "zihin"
    z.mkdir()
    (z / "gunluk.tsv").write_text(
        "tarih\togrenme_dk\tders_dk\turetim_dk\toperasyon_dk\treview_dk\tburokrasi_dk\tmeta_dk\ttemalar\tag_sinir\n"
        + "".join(f"{g.isoformat()}\t10\t20\t30\t5\t15\t0\t6\t{GIZLI}\t2.5\n" for g in gunler))
    t = tmp_path / "tahmin" / "donmus"
    t.mkdir(parents=True)
    (t / "2030-02-28.json").write_text(json.dumps({"hedef": "2030-02-28", "hedefler": {"odak_dk": {"nokta": 240.0}},
                                                    "panel": {"cv_odak": [["x", 250.0, 240.0], ["y", 230.0, 240.0]]}}))
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CFV_ZIHIN", str(z))
    monkeypatch.setenv("CFV_TAHMIN", str(tmp_path / "tahmin"))
    monkeypatch.setenv("CFV_KONUM", str(tmp_path / "yok"))
    return tmp_path


def test_tempo_ve_projeksiyon(ortam):
    ctx = gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ))
    assert ctx["n30"] == 30 and ctx["k30"]["agent"] == pytest.approx(240)
    assert ctx["k30"]["diger"] == pytest.approx(10)
    assert ctx["z30"]["ogrenme"] == pytest.approx(30)          # öğrenme + ders
    assert ctx["h_atilan"] >= 1 and "2029-W49" not in {h["hafta"] for h in ctx["haftalik"]}
    assert all(h["gun"] >= 3 for h in ctx["haftalik"])
    html = gd.sayfa(ctx)
    assert "1 yılda 1.460 saat agent ve terminal, 365 saat video, agentlarla 182 saat öğrenme." in html
    assert GIZLI not in html and "<script" not in html
    # sağlık/ruh hali verisi gizli linkli statik sayfada ASLA yok (uyku, kilo, kalori, sinir) — 'Gün gün' dahil
    low = html.lower()
    for yasak in ("uyku", "uyudu", "kilo", "kalori", "kcal", "protein", "sinir", "öfke"):
        assert yasak not in low, yasak
    gun_gun = html.split("Gün gün")[1].split("</section>")[0]
    assert "Odak" in gun_gun and "sa<" not in gun_gun


def test_saglik_kaynagi_okunmaz(ortam, monkeypatch):
    """Uyku dosyası ortamda olsa bile gidis onu hiç okumaz (env adı da yok)."""
    u = ortam / "uyku.tsv"
    u.write_text("gece\tuyuma\tuyanma\tsüre_sa\n2030-02-27\t2030-02-27T23:00\t2030-02-28T07:00\t8.00\n")
    monkeypatch.setenv("CFV_UYKU", str(u))
    html = gd.sayfa(gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ)))
    assert "uyku" not in html.lower() and "8 sa" not in html
    assert "CFV_UYKU" not in Path(gd.__file__).read_text()


def test_yelpaze_senaryolari(ortam):
    ctx = gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ))
    Y = {y["ad"]: y for y in ctx["yelpaze"]}
    assert set(Y) == {"Model", "Son 30 gün gibi", "Son 7 gün gibi", "En iyi haftan gibi", gd.SENARYO_ODAK}
    for y in Y.values():
        assert y["p10"] <= y["p50"] <= y["p90"]
    # dağılma senaryosu: her güne 0.05 × 400 = 20 dk → 30 günde +10 sa
    assert Y[gd.SENARYO_ODAK]["p50"] - Y["Son 30 gün gibi"]["p50"] == pytest.approx(10, abs=1.5)
    assert Y["Model"]["p50"] == pytest.approx(120, abs=6)       # 240 dk/gün ± 10 → 120 sa


def test_zihin_yoksa_bolum_gizli(ortam, monkeypatch):
    monkeypatch.setenv("CFV_ZIHIN", str(ortam / "yok"))
    html = gd.sayfa(gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ)))
    assert "Agentlarla konuşurken" not in html and "öğrenme" not in html.split("<h1>")[1].split("</h1>")[0]


def test_hizali_odak_eslemesi(tmp_path):
    b = tmp_path / "odak_bloklari.tsv"
    b.write_text("tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin\n"
                 "tespit\t2030-01-01\t09:00\t10:40\t100\t100\tagent\n"        # zihin payıyla bölünür
                 "tespit\t2030-01-01\t11:00\t11:30\t30\t30\tis-probot\n"      # doğrudan üretim
                 "tespit\t2030-01-01\t12:00\t12:20\t20\t20\tiletisim\n"       # hedef dışı
                 "tespit\t2030-01-02\t09:00\t09:50\t50\t50\tterminal\n"       # prompt kaydı yok → bilinmez
                 "workmode-tamam\t2030-01-01\t09:00\t10:00\t60\t60\tagent\n")  # tespit değil: sayılmaz
    z = tmp_path / "gunluk.tsv"
    z.write_text("tarih\togrenme_dk\tders_dk\turetim_dk\toperasyon_dk\treview_dk\tburokrasi_dk\tkisisel_dk\tmeta_dk\ttemalar\n"
                 f"2030-01-01\t10\t20\t30\t0\t40\t0\t0\t0\t{GIZLI}\n")
    hz = gd.hizali_odak(b, gd.zihin_paylari(z))
    g1 = hz["2030-01-01"]
    assert g1["ogrenme"] == pytest.approx(10) and g1["ders"] == pytest.approx(20)
    assert g1["uretim"] == pytest.approx(30 + 30) and g1["hizasiz"] == pytest.approx(40 + 20)
    assert hz["2030-01-02"] == {"bilinmez": 50}


def test_sayfada_hizali_odak(ortam):
    wt = ortam / "data" / "processed" / "worktrack"
    rows = ["tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin"] + [
        f"tespit\t{(BUGUN - dt.timedelta(days=k)).isoformat()}\t09:00\t11:00\t120\t100\tagent" for k in range(1, 31)]
    (wt / "odak_bloklari.tsv").write_text("\n".join(rows) + "\n")
    html = gd.sayfa(gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ)))
    # zihin fixture: öğrenme 10, ders 20, üretim 30, operasyon 5, review 15, meta 6. Etiket dosyası yok → operasyon
    # "yarı hizalı" (toplama katılmaz): hizalı 60/86 × 100 = 69.8
    assert "Hedefe hizalı odak" in html and ">70<small>dk/gün" in html
    assert "Yarı hizalı" in html and GIZLI not in html


def test_operasyon_agent_kokuyle_bolunur(ortam):
    wt = ortam / "data" / "processed" / "worktrack"
    rows = ["tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin"] + [
        f"tespit\t{(BUGUN - dt.timedelta(days=k)).isoformat()}\t09:00\t11:00\t120\t100\tagent" for k in range(1, 31)]
    (wt / "odak_bloklari.tsv").write_text("\n".join(rows) + "\n")
    ara = ortam / "zihin" / ".ara"
    ara.mkdir()
    sat = []
    for k in range(1, 31):
        g = (BUGUN - dt.timedelta(days=k)).isoformat()
        for kok, dk in (("probot", 3.0), ("server-main", 1.0), ("zaganos", 1.0)):     # probot %60, altyapı %20, belirsiz %20
            sat.append(json.dumps({"gun": g, "kova": "OPERASYON", "kok": kok, "dk": dk, "metin": GIZLI}))
        sat.append(json.dumps({"gun": g, "kova": "URETIM", "kok": "server-main", "dk": 9.0, "metin": GIZLI}))
    (ara / "etiketli.jsonl").write_text("\n".join(sat) + "\n")
    ctx = gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ))
    h = ctx["hz30"]
    # günlük 100 dk agent odağı; operasyon payı 5/86 → probot 0.6, belirsiz 0.2, altyapı 0.2 (hedef dışına)
    assert h["operasyon"] == pytest.approx(100 * 5 / 86 * 0.6)
    assert h["yari"] == pytest.approx(100 * 5 / 86 * 0.2)
    assert h["hizasiz"] == pytest.approx(100 * (21 / 86 + 5 / 86 * 0.2))
    html = gd.sayfa(ctx)
    hiz = 100 * (60 + 3) / 86
    assert f">{hiz:.0f}<small>dk/gün" in html and GIZLI not in html


def test_model_durust_notu(ortam):
    t = ortam / "tahmin" / "donmus"
    (t / "2030-02-28.json").write_text(json.dumps({
        "hedef": "2030-02-28", "hedefler": {"odak_dk": {"nokta": 240.0, "mae": {"model": 107.6, "son7": 108.2},
                                                         "mae_son15": {"model": 77.6, "son7": 67.9}}},
        "agirlik": {"yari_omur_gun": 21.0, "secim": {"odak_dk": "agirlikli"}},
        "panel": {"cv_odak": [["x", 250.0, 240.0], ["y", 230.0, 240.0]]}}))
    html = gd.sayfa(gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ)))
    assert "Dürüst not" in html and "başabaş" in html and "108 dk/gün" in html
    assert "Son 15 günde model 78, taban 68 dk" in html and "zaman ağırlıklı" in html


def test_son_tahmin_yeni_bicim_adi(tmp_path):
    import json as _j
    don = tmp_path / "donmus"
    don.mkdir()
    (don / "2030-01-05.json").write_text(_j.dumps({
        "hedef": "2030-01-05", "hedefler": {"odak_dk": {"nokta": 200.0, "mae": {"model": 110, "son7": 100}}},
        "birincil": {"yontem": {"odak_dk": "son7"}}, "panel": {"cv_odak": [["2030-01-01", 210.0, 200.0]]}}))
    m = gd.son_tahmin(don)
    assert m["ad"] == "Tahmin (son 7 gün)" and m["nokta"] == 200.0 and m["err"] == [10.0]


def test_ana_akista_gelistirici_dili_yok_ve_tek_vurgu(ortam):
    """Yöntem/geliştirici notları en alttaki kapalı "Nasıl hesaplandı?"da; renkler stil.css değişkenleri (hex yok)."""
    import re
    wt = ortam / "data" / "processed" / "worktrack"
    rows = ["tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin"] + [
        f"tespit\t{(BUGUN - dt.timedelta(days=k)).isoformat()}\t09:00\t11:00\t120\t100\tagent" for k in range(1, 31)]
    (wt / "odak_bloklari.tsv").write_text("\n".join(rows) + "\n")
    html = gd.sayfa(gd.topla(BUGUN, dt.datetime.combine(BUGUN, dt.time(8), DEFAULT_TZ)))
    govde = html.split("</style>", 1)[1]
    ana, nasil = govde.split("<summary>Nasıl hesaplandı?</summary>", 1)
    assert ana.rstrip().endswith("<details>"), "Nasıl hesaplandı? varsayılan kapalı olmalı"
    assert "<section" not in nasil.split("</details>", 1)[1], "Nasıl hesaplandı? sayfanın en altında olmalı"
    for k in ("LightGBM", "TabPFN", "son7", "bootstrap", "4000 kez", "taze küme", "/srv/", "Şaşkınlık", "yüzdelik",
              "Dağılma", "worktrack_analiz", "Prompt dikkat süresi"):
        assert k not in ana, k
    assert "bootstrap" in nasil and "/srv/cfv/hedefler.md" in nasil and "Prompt dikkat süresi" in nasil
    assert "geride" not in html and not re.search(r">\d+(?:[.,]\d+)?s<", html)
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", govde)                  # gövdede hex renk yok: hepsi var(--…)
    for eski in ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#6a4ce2", "#008a17", "#84b9f3"):
        assert eski not in html, eski                                    # gökkuşağı paleti gitti


def test_stil_css_renkleri_tek_yerde():
    """stil.css tek başına yayınlanır: hex yalnız :root'ta bir kez; yeşil "iyi" yok; değerler tokens.css ile aynı."""
    import re
    css = (Path(gd.__file__).parent / "gelecek_stil" / "stil.css").read_text()
    kok = re.search(r":root \{(.*?)\n\}", css, re.S)
    assert kok and not re.findall(r"#[0-9a-fA-F]{3,6}\b", css.replace(kok.group(0), ""))
    assert "--good" not in css and "#0ca30c" not in css
    tokens = (Path(gd.__file__).parent / "static" / "tokens.css").read_text()
    tv = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{3,6})\b", tokens))
    sv = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{3,6})\b", kok.group(1)))
    for ad in ("text", "text-2", "muted", "accent", "accent-ink", "warn", "bad", "kat-ders", "kat-ogrenme", "kat-uretim",
               "kat-operasyon", "kat-diger", "daginik"):
        assert sv[ad].lower() == tv[ad].lower(), ad
