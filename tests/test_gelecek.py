"""Gelecek paneli testleri — tamamen SENTETİK (uydurma tahmin, profil ve worktrack satırları)."""

from __future__ import annotations

import datetime as dt
import re
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest

from cfv import worktrack_analiz as wa
from cfv.timeutil import DEFAULT_TZ
from cfv_site import gelecek as g

GUN = dt.date(2030, 1, 4)
GIZLI = "GIZLI-PENCERE-BASLIGI-xyz"


def _tahmin(cerci=True):
    d = {"hedef": GUN.isoformat(), "uretim": "2030-01-03T22:00+03:00", "egitim_gun": 50,
         "yarin_ozellik": {"son7_odak": 200.0, "son7_aktif": 400.0, "son7_dagilma": 0.15, "yer_ev": 1.0, "yer_okul": 0.0},
         "hedefler": {"odak_dk": {"nokta": 300.0}, "net_aktif_dk": {"nokta": 420.0}, "dagilma_payi": {"nokta": 0.1}}}
    if cerci:
        d["cerci_blok_payi"] = {"odak": 0.4, "aktif": 0.4, "dag": 0.2}
    return d


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    t = tmp_path / "tahmin"
    (t / "donmus").mkdir(parents=True)
    (t / "donmus" / f"{GUN}.json").write_text(json.dumps(_tahmin()))
    rows = ["tarih\todak_dk"] + [f"2029-12-{d:02d}\t{100 + d * 5}" for d in range(1, 31)]
    (t / "ozellikler.tsv").write_text("\n".join(rows) + "\n")
    (t / "cv-odak_dk.tsv").write_text("tarih\tgercek\tmodel\n" + "".join(
        f"2029-12-{d:02d}\t{150 + d * 4}\t200\n" for d in range(1, 21)))
    v = tmp_path / "verim"
    v.mkdir()
    (v / "saat-profili.tsv").write_text("yer\tsaat\tgun_sayisi\taktif_dk_ort\todak_dk_ort\n" + "".join(
        f"EV\t{h:02d}\t5\t20\t{10 if 8 <= h <= 22 else 0}\n" for h in range(24)))
    data = tmp_path / "data"
    (data / "processed" / "worktrack").mkdir(parents=True)
    (data / "processed" / "worktrack" / "odak_bloklari.tsv").write_text(
        "tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\n" + "".join(
            f"tespit\t2029-12-{d:02d}\t09:00\t11:00\t120\t{100 + d * 5}\n" for d in range(1, 31)))
    d0 = dt.datetime.combine(GUN, dt.time(9), DEFAULT_TZ).timestamp()
    akt = [{"start": d0 + i * 60, "end": d0 + (i + 1) * 60, "dur": 60, "class": "kitty",
            "title": f"rush ornek {GIZLI}"} for i in range(90)]  # 09:00–10:30 terminal: tek odak bloğu
    akt.append({"start": d0 + 95 * 60, "end": d0 + 105 * 60, "dur": 600, "class": "google-chrome",
                "title": f"YouTube - {GIZLI} - Google Chrome"})
    a = tmp_path / "activity.jsonl"
    a.write_text("\n".join(json.dumps(r) for r in akt) + "\n")
    monkeypatch.setenv("CFV_TAHMIN", str(t))
    monkeypatch.setenv("CFV_VERIM", str(v))
    monkeypatch.setenv("CFV_DATA", str(data))
    monkeypatch.setenv("CFV_AKTIVITE", str(a))
    return tmp_path


def test_tahmin_araliklari(ortam):
    T = g.tahmin_oku(ortam / "tahmin" / "donmus" / f"{GUN}.json")
    assert T["odak"] == pytest.approx([120.0, 180.0])           # 200×0.6, 300×0.6
    assert T["aktif"] == pytest.approx([240.0, 252.0])
    assert T["dag"] == pytest.approx(sorted([0.15 * 0.8 / 0.6, 0.1 * 0.8 / 0.6]))
    assert T["misafir"] == g.MISAFIR_VARSAYILAN and T["yer"] == "EV"


def test_profil_misafir_bosluk(ortam):
    F = g.profil(ortam / "verim" / "saat-profili.tsv", "EV", (10.5, 16.5))
    assert F[0] == 0 and F[24] == pytest.approx(1.0)
    assert F[16] - F[11] == pytest.approx(0.0)                   # 11–16 arası PC yok
    assert all(b >= a for a, b in zip(F, F[1:]))


def test_gerceklesen_odak_ve_dagitici(ortam):
    rows = g.bugun_satirlari(Path(ortam / "activity.jsonl"), GUN)
    G = g.gerceklesen(rows, GUN, wa.Kategorici([]))
    assert sum(G["odak"]) == pytest.approx(90, abs=1)            # tek 90 dk blok
    assert sum(G["aktif"]) == pytest.approx(100, abs=1)
    assert sum(G["dag"]) == pytest.approx(10, abs=1)             # YouTube = video (dağıtıcı)
    assert G["son"] == pytest.approx(10 + 45 / 60, abs=0.01)


def test_yuzdelik_ve_turkce_ek():
    assert g.yuzdelik([1, 2, 3, 4], 2.5) == 0.5
    assert g.pct_ek(0.67) == "%67'sinden" and g.pct_ek(0.40) == "%40'ından" and g.pct_ek(0.5) == "%50'sinden"
    assert g.pct_ek(1.0) == "%100'ünden" and g.pct_ek(0.03) == "%3'ünden" and g.pct_ek(0.9) == "%90'ından"


def _ana_ve_nasil(html: str) -> tuple[str, str]:
    """(ana akış, "Nasıl hesaplandı?" içeriği). Bölüm sayfanın en sonunda, varsayılan kapalı olmalı."""
    assert html.count("<details") == 1 and "<summary>Nasıl hesaplandı?</summary>" in html
    ana, nasil = html.split("<details", 1)
    assert nasil.startswith(">"), "details varsayılan kapalı olmalı (open yok)"
    sonra = nasil.split("</details>", 1)[1]
    assert "<section" not in sonra and "<h2" not in sonra, "Nasıl hesaplandı? sayfanın en altında olmalı"
    return ana, nasil


GELISTIRICI = ("LightGBM", "TabPFN", "son7", "bootstrap", "4000 kez", "taze küme", "/srv/", "Şaşkınlık", "yüzdelik",
               "Dağılma", "CV", "model vs ben", "Geçmek için")


def test_ana_akista_gelistirici_dili_yok(ortam):
    """Model adları, ham sayılar, açıklanmamış KPI'lar yalnız en alttaki kapalı "Nasıl hesaplandı?"da."""
    for saat in (dt.time(5), dt.time(10, 45), dt.time(22, 30)):
        html = g.uret(GUN, dt.datetime.combine(GUN, saat, DEFAULT_TZ))
        ana, nasil = _ana_ve_nasil(html)
        ana = re.sub(r"<style>.*?</style>", "", ana, flags=re.S)          # gömülü font base64'ü
        for k in GELISTIRICI:
            assert k not in ana, (saat, k)
        assert "geride" not in html and "dot good" not in html
        assert not re.search(r">\d+(?:[.,]\d+)?s<", html)                 # eksen "6s" değil
    assert "LightGBM" in nasil and "Şaşkınlık" in nasil


def test_sayfa_aksam_ve_gizlilik(ortam):
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(22, 30), DEFAULT_TZ))
    ana, nasil = _ana_ve_nasil(html)
    assert "Model 120–180 dk dedi, sen 90 dk yaptın" in ana              # başlık: yalnız aralık, model adı yok
    assert "Model 180, son 7 gün 120 dedi." in nasil                     # eski biçim: ikisi de, blok düşülmüş
    assert GIZLI not in html and "rush" not in html and "YouTube" not in html
    assert 'http-equiv="refresh" content="300"' in html and "<script" not in html


def test_sayfa_gunduz_ve_erken(ortam):
    h = g.uret(GUN, dt.datetime.combine(GUN, dt.time(10, 45), DEFAULT_TZ))
    m = re.search(r"<h1>.*</h1>", h).group(0)
    assert "10:45 itibarıyla 90 dk odak" in m and "modelin üstündesin" in m, m
    h = g.uret(GUN, dt.datetime.combine(GUN - dt.timedelta(days=1), dt.time(23, 0), DEFAULT_TZ))
    assert "gün henüz başlamadı" in h


def test_son_tahmin_gunu(ortam):
    assert g.son_tahmin_gunu(GUN - dt.timedelta(days=1)) == GUN   # akşam: yarının tahmini
    assert g.son_tahmin_gunu(GUN) == GUN
    assert g.son_tahmin_gunu(GUN + dt.timedelta(days=1)) == GUN   # gece yarısı sonrası: dünün sonucu


def test_gece_dondurmasi_misafirsiz_ve_gomulu_ek(ortam, monkeypatch):
    """Gece dondurması: misafir_blok null → blok düşülmez; panel ekleri paylaşılan dosyalar yerine kullanılır."""
    d = _tahmin()
    d["misafir_blok"] = None
    d["panel"] = {"cv_odak": [["2029-12-01", 260.0, 250.0]] * 10,
                  "gecmis_odak": [[f"2029-12-{k:02d}", 50.0 + k] for k in range(1, 11)],
                  "saat_profili": [["EV", h, 10.0 if 8 <= h <= 22 else 0.0] for h in range(24)]}
    (ortam / "tahmin" / "donmus" / f"{GUN}.json").write_text(json.dumps(d))
    T = g.tahmin_oku(ortam / "tahmin" / "donmus" / f"{GUN}.json")
    assert T["misafir"] is None and T["odak"] == [200.0, 300.0]
    for f in ("ozellikler.tsv", "cv-odak_dk.tsv"):        # paylaşılan dosyalar olmadan da çalışmalı
        (ortam / "tahmin" / f).unlink()
    monkeypatch.setenv("CFV_VERIM", str(ortam / "yok"))
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(23), DEFAULT_TZ))
    assert "10 günün en iyisi" in html or "Geçmiş 10 günün" in html
    assert "PC başında" not in html


def _sahte_betikler(kok: Path) -> tuple[Path, Path]:
    v, t = kok / "verim", kok / "tahmin"
    v.mkdir()
    t.mkdir()
    (v / "verim.py").write_text(
        "from pathlib import Path\nOUT = Path('/YAZMA')\n"
        "def main():\n"
        "    (OUT / 'gunluk-verim.tsv').write_text('tarih\\todak_dk\\n')\n"
        "    (OUT / 'saat-profili.tsv').write_text('yer\\tsaat\\todak_dk_ort\\nEV\\t09\\t12.5\\n')\n"
        "    return 0\n")
    (t / "model.py").write_text(
        "import json, sys\nfrom pathlib import Path\nOUT = VERIM = PROFIL = Path('/YAZMA')\n"
        "class X:\n    index = [0, 1, 2]\n"
        "class R:\n    def fit(self, X, y, sample_weight=None):\n        self.w = sample_weight\n        return self\n"
        "def model(params=None, **kw):\n    return R()\n"
        "def tablo(hedef):\n"
        "    return {'tarih': ['2029-12-01', '2029-12-22', '2030-01-04', hedef], 'odak_dk': [1, 2, 3, None]}, {}\n"
        "def main():\n"
        "    assert VERIM.exists() and PROFIL.exists()\n"
        "    h = sys.argv[sys.argv.index('--hedef') + 1]\n"
        "    tablo(h)\n"
        "    w = model().fit(X(), [1, 2, 3]).w\n"
        "    (OUT / 'agirlik.json').write_text(json.dumps(w))\n"
        "    m = 205 if w else 200\n"
        "    (OUT / 'cv-odak_dk.tsv').write_text(f'tarih\\tgercek\\tmodel\\tson7\\n2029-12-01\\t210\\t{m}\\t190\\n')\n"
        "    (OUT / 'ozellikler.tsv').write_text('tarih\\todak_dk\\n2029-12-01\\t210\\n' + h + '\\t\\n')\n"
        "    mae = {'model': 5.0 if w else 10.0}\n"
        "    (OUT / 'sonuc.json').write_text(json.dumps({'hedef': h, 'hedefler': {k: {'nokta': 2.0 if w else 1.0,\n"
        "        'mae': mae, 'mae_son15': mae} for k in ('odak_dk', 'net_aktif_dk', 'dagilma_payi')},\n"
        "        'cerci_blok_payi': {'odak': 0.3}, 'yarin_ozellik': {'son7_odak': 150.0, 'son7_aktif': None,\n"
        "        'dun_aktif': 300.0, 'son7_dagilma': None, 'dun_dagilma': None}}))\n"
        "    return 0\n")
    return v, t


def test_tahmin_dondur_yazar_ve_ustune_yazmaz(tmp_path, monkeypatch):
    from cfv_site import tahmin_dondur as td
    v, t = _sahte_betikler(tmp_path)
    monkeypatch.setenv("CFV_VERIM", str(v))
    monkeypatch.setenv("CFV_TAHMIN", str(t))
    monkeypatch.setenv("CFV_VERIM_PY", sys.executable)
    monkeypatch.setenv("CFV_TAHMIN_PY", sys.executable)
    don, cal = tmp_path / "donmus", tmp_path / "calisma"
    # dağılmada hiç taban yok → LightGBM'e düşer ve uyarır: dosya yazılır, çıkış 2 (servis "failed" görünsün)
    assert td.main(["--hedef", "2030-01-05", "--donmus", str(don), "--calisma", str(cal)]) == 2
    p = don / "2030-01-05.json"
    d = json.loads(p.read_text())
    assert d["misafir_blok"] is None and d["dondurma"]["kaynak"] == "cfv_site.tahmin_dondur"
    assert d["panel"]["cv_odak"] == [["2029-12-01", 210.0, 190.0]]      # birincil son7'nin CV'si (gerçek − son7)
    assert d["agirlik"]["secim"]["odak_dk"] == "agirlikli"
    # birincil: son7 → yoksa dün → yoksa son gözlem; LightGBM gölgede (seçilen ağırlıklı, ikisi de duruyor)
    assert d["birincil"]["yontem"] == {"odak_dk": "son7", "net_aktif_dk": "dun", "dagilma_payi": "lightgbm_yedek"}
    assert d["hedefler"]["odak_dk"]["nokta"] == 150.0 and d["hedefler"]["net_aktif_dk"]["nokta"] == 300.0
    assert d["golge"]["secilen"]["odak_dk"]["nokta"] == 2.0
    assert d["golge"]["duz"]["odak_dk"]["nokta"] == 1.0 and d["golge"]["agirlikli"]["odak_dk"]["nokta"] == 2.0
    assert d["gecis"]["odak_dk"]["n"] == 0 and d["gecis"]["odak_dk"]["gecer"] is False   # taze kümede donmuş gün yok
    assert d["dondurma"]["surum"] == 4 and d["golge"]["tabpfn"] is None and "TabPFN" in d["golge_uyarilar"][0]
    assert "uyarilar" in d and not any("TabPFN" in u for u in d["uyarilar"])    # panelin eksik girdi uyarısına girmez
    assert d["gecis_tabpfn"]["odak_dk"]["n"] == 0 and d["gecis_tabpfn"]["odak_dk"]["bakis"] == 1
    assert len((don / "LOOKS-canli.jsonl").read_text().splitlines()) == 6        # 3 hedef × (taze TabPFN + CV LightGBM)
    assert d["agirlik"]["mae"]["odak_dk"] == {"duz": 10.0, "agirlikli": 5.0}
    w = json.loads((cal / "tahmin-agirlikli" / "agirlik.json").read_text())
    assert w == pytest.approx([0.5 ** (34 / 21), 0.5 ** (13 / 21), 1.0])  # en yeni gün 1, yarı ömür 21 gün
    assert json.loads((cal / "tahmin-duz" / "agirlik.json").read_text()) is None
    assert d["panel"]["gecmis_odak"] == [["2029-12-01", 210.0]]        # hedef satırı (boş) alınmaz
    assert d["panel"]["saat_profili"] == [["EV", 9, 12.5]]
    assert p.stat().st_mode & 0o777 == 0o400
    assert not (v / "gunluk-verim.tsv").exists() and not (t / "sonuc.json").exists()   # paylaşılan dizinlere yazılmadı
    eski = p.read_bytes()
    assert td.main(["--hedef", "2030-01-05", "--donmus", str(don), "--calisma", str(cal)]) == 0
    assert p.read_bytes() == eski                                        # ikinci koşu dokunmaz
    # yarışta da (dosya model koşarken oluşmuşsa) üstüne yazılmaz
    assert td.dondur(d, {}, "2030-01-05", don, dt.datetime.now(DEFAULT_TZ)) is None


def test_birlestir_hedef_bazinda_secer():
    from cfv_site import tahmin_dondur as td

    def s(od, ak, dg):
        return {"hedef": "x", "hedefler": {h: {"nokta": n, "mae": {"model": m}, "mae_son15": {"model": m}}
                                          for h, (n, m) in zip(td.HEDEFLER, (od, ak, dg))}}
    d, secim = td.birlestir(s((1, 10), (1, 10), (1, 0.1)), s((2, 9), (2, 11), (2, 0.1)))
    assert secim == {"odak_dk": "agirlikli", "net_aktif_dk": "duz", "dagilma_payi": "duz"}   # eşitlikte ağırlıksız
    assert [d["hedefler"][h]["nokta"] for h in td.HEDEFLER] == [2, 1, 1]
    d, secim = td.birlestir(s((1, 10), (1, 10), (1, 0.1)), None)
    assert set(secim.values()) == {"duz"} and "agirlikli" not in d["agirlik"]["mae"]["odak_dk"]


def test_dogruluk_notu():
    from cfv_site import gelecek as g
    d = {"hedefler": {"odak_dk": {"mae": {"model": 90.0, "son7": 120.0}}}}
    assert "model %25 daha iyi" in g.dogruluk_notu(d)
    d = {"hedefler": {"odak_dk": {"mae": {"model": 130.0, "son7": 100.0}}}, "agirlik": {"secim": {"odak_dk": "duz"}}}
    n = g.dogruluk_notu(d)
    assert "taban %30 daha iyi" in n and "ağırlıksız" in n
    assert g.dogruluk_notu({"hedefler": {"odak_dk": {}}}) is None


# ------------------------------------------------------------------ son7 birincil, gölge, geçiş ölçütü
def _cv_dizin(tmp_path, n, model_fark, gurultu=0.0, seed=1):
    import random
    rng = random.Random(seed)
    t = tmp_path / f"cv{n}-{model_fark}-{gurultu}"
    t.mkdir()
    sat = ["tarih\tgercek\tmodel\tson7\tdun"]
    for i in range(n):
        gercek = 200 + 50 * ((i * 7) % 5 - 2)
        son7 = gercek + (40 if i % 2 else -40)                  # |son7 hatası| = 40
        model = gercek + (40 - model_fark + rng.uniform(-gurultu, gurultu)) * (1 if i % 3 else -1)
        sat.append(f"{(dt.date(2029, 1, 1) + dt.timedelta(days=i)).isoformat()}\t{gercek}\t{model}\t{son7}\t{gercek}")
    for h in ("odak_dk", "net_aktif_dk", "dagilma_payi"):
        (t / f"cv-{h}.tsv").write_text("\n".join(sat) + "\n")
    (t / "ozellikler.tsv").write_text("tarih\todak_dk\n2029-01-01\t111\n")
    return t


def test_lightgbm_taze_ciftleri_her_bicimden(tmp_path):
    """LightGBM geçişi de taze kümede, donmuş tahminlerle: eski 4 Ara biçimi (hedefler = LightGBM, taban yarin_ozellik),
    SURUM 3 (golge.secilen + birincil son7), SURUM 4 (TabPFN tabanı)."""
    from cfv_site import tahmin_dondur as td
    don, th = tmp_path / "donmus", tmp_path / "tahmin"
    don.mkdir()
    th.mkdir()
    (don / "2030-01-01.json").write_text(json.dumps({"hedefler": {"odak_dk": {"nokta": 300.0}},
                                                     "yarin_ozellik": {"son7_odak": 200.0}}))
    (don / "2030-01-02.json").write_text(json.dumps({"hedefler": {"odak_dk": {"nokta": 210.0}},
        "golge": {"secilen": {"odak_dk": {"nokta": 260.0}}}, "birincil": {"yontem": {"odak_dk": "son7"}}}))
    (don / "2030-01-03.json").write_text(json.dumps({"hedefler": {"odak_dk": {"nokta": 999.0}},
        "golge": {"secilen": {"odak_dk": {"nokta": 250.0}}, "tabpfn": {"hedefler": {"odak_dk": {"nokta": 1, "taban": 230.0}}}},
        "birincil": {"yontem": {"odak_dk": "tabpfn_kalinti"}}}))
    (th / "ozellikler.tsv").write_text("tarih\todak_dk\n2030-01-01\t250\n2030-01-02\t250\n2030-01-03\t250\n")
    c = td.taze_ciftler(don, th, "2030-01-09", "odak_dk", ("2030-01-01", None, 60), "lightgbm")
    assert [(x["golge"], x["son7"]) for x in c] == [(300.0, 200.0), (260.0, 210.0), (250.0, 230.0)]
    g_ = td.taze_gecis(c)
    assert g_["fark"] == pytest.approx(((50 - 50) + (10 - 40) + (0 - 20)) / 3, abs=1e-3) and not g_["gecer"]


def test_birincil_son7_aralik_ve_gecis(tmp_path):
    from cfv_site import tahmin_dondur as td
    lg = {h: {"nokta": 999.0, "mae": {"model": 1.0, "son7": 2.0}, "mae_son15": {}, "cv_gun": 38} for h in td.HEDEFLER}
    d = {"hedef": "2029-06-01", "hedefler": lg, "agirlik": {"secim": {h: "duz" for h in td.HEDEFLER}},
         "yarin_ozellik": {"son7_odak": 200.0, "son7_aktif": None, "dun_aktif": None, "son7_dagilma": 0.1}}
    b = td.birincil_yap(d, _cv_dizin(tmp_path, 38, 10))
    o = b["hedefler"]["odak_dk"]
    assert o["yontem"] == "son7" and o["nokta"] == 200.0 and o["kalinti_n"] == 38
    assert o["cv_aralik_10_90"] == pytest.approx([160.0, 240.0])   # kalıntılar ±40
    assert b["hedefler"]["net_aktif_dk"]["yontem"] == "son_gozlem" or b["hedefler"]["net_aktif_dk"]["nokta"] is not None
    assert b["golge"]["secilen"]["odak_dk"]["nokta"] == 999.0 and b["birincil"]["taze_gun"] == td.TAZE_GUN
    assert b["birincil"]["yontem"]["odak_dk"] == "son7"            # CV ne derse desin: taze değerlendirme yoksa geçiş yok
    # taze kümede LightGBM geçerse → o hedefte birincil LightGBM
    cv = _cv_dizin(tmp_path, 120, 10)
    lg_gec = {"odak_dk": {"n": 60, "gerekli_n": 60, "fark": -8.0, "aralik_95": [-15.0, -1.0], "gecer": True}}
    b2 = td.birincil_yap(d, cv, None, None, lg_gec)
    assert b2["birincil"]["yontem"]["odak_dk"] == "lightgbm" and b2["hedefler"]["odak_dk"]["nokta"] == 999.0
    assert b2["gecis"]["odak_dk"]["fark"] == -8.0 and b2["gecis"]["net_aktif_dk"]["gecer"] is False
    # ikisi de geçerse taze farkı küçük olan
    tp = {"hedefler": {"odak_dk": {"nokta": 230.0, "taban": 200.0}}}
    tp_gec = {"odak_dk": dict(lg_gec["odak_dk"], fark=-12.0)}
    assert td.birincil_yap(d, cv, tp, tp_gec, lg_gec)["birincil"]["yontem"]["odak_dk"] == "tabpfn_kalinti"
    tp_gec["odak_dk"]["fark"] = -3.0
    assert td.birincil_yap(d, cv, tp, tp_gec, lg_gec)["birincil"]["yontem"]["odak_dk"] == "lightgbm"


def _yeni_bicim():
    d = _tahmin(cerci=False)
    d["misafir_blok"] = None
    d["golge"] = {"secilen": d["hedefler"]}
    d["hedefler"] = {"odak_dk": {"nokta": 200.0, "cv_aralik_25_75": [170.0, 230.0], "cv_aralik_10_90": [120.0, 280.0],
                                 "mae": {"model": 110.0, "son7": 100.0}},
                     "net_aktif_dk": {"nokta": 400.0}, "dagilma_payi": {"nokta": 0.15}}
    d["birincil"] = {"yontem": {"odak_dk": "son7"}, "gecis_gun": 90}
    d["gecis"] = {"odak_dk": {"n": 38, "gerekli_n": 90, "fark": 6.0, "aralik_95": [-26.0, 31.0], "gecer": False}}
    return d


def test_yeni_bicim_sayfa(ortam):
    (ortam / "tahmin" / "donmus" / f"{GUN}.json").write_text(json.dumps(_yeni_bicim()))
    T = g.tahmin_oku(ortam / "tahmin" / "donmus" / f"{GUN}.json")
    assert T["yeni"] and T["odak"] == [170.0, 230.0] and T["nokta"] == 200.0 and T["model_odak"] == 300.0
    assert [k[0] for k in T["kiyas"]] == ["Son 7 gün (birincil)", "LightGBM (gölge)"]
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(22, 30), DEFAULT_TZ))
    ana, nasil = _ana_ve_nasil(html)
    assert "Tahmin 170–230 dk dedi, sen 90 dk yaptın" in ana and "LightGBM" not in ana
    assert "Son 7 gün 200, LightGBM 300 dedi." in nasil
    assert "LightGBM gölgede" in nasil and "Tahminler" in nasil and ">+110<" in nasil and ">+210<" in nasil
    sabah = g.uret(GUN, dt.datetime.combine(GUN, dt.time(5, 0), DEFAULT_TZ))
    ana, nasil = _ana_ve_nasil(sabah)
    assert "Tahmin bugün için 170–230 dk odak diyor" in ana and "LightGBM 300" in nasil


def test_eski_bicim_son7_yaninda(ortam):
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(9, 0), DEFAULT_TZ))
    assert "model 300 · son7 200" in html and "Ham tahminler model 300, son 7 gün 200 dk" in html


# ------------------------------------------------------------------ gün içi güncelleme (deney/saat_deney.py yöntemi)
def _blok_satirlari(gun, bas, bitis, sinif="kitty"):
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp()
    return [{"start": d0 + m * 60, "end": d0 + (m + 1) * 60, "dur": 60, "class": sinif, "title": GIZLI}
            for m in range(int(bas * 60), int(bitis * 60))]


def test_bilinen_odak_yalniz_25dk_dolmus_blok():
    rows = _blok_satirlari(GUN, 11.0, 12.5) + _blok_satirlari(GUN, 13.0, 13.25)   # ikincisi 15 dk: hiç blok değil
    bl = g.odak_bloklari(rows, wa.Kategorici([]))
    d0 = g._gun0(GUN)
    assert g.bilinen_odak(bl, d0, d0 + 12 * 3600, d0 + 12 * 3600) == pytest.approx(60, abs=1)   # 11–12, kalanı sonra
    assert g.bilinen_odak(bl, d0, d0 + 11.3 * 3600, d0 + 11.3 * 3600) == 0       # 18 dk: henüz odak değil
    bl2 = g.odak_bloklari(_blok_satirlari(GUN, 11.75, 12.5), wa.Kategorici([]))
    assert g.bilinen_odak(bl2, d0, d0 + 12 * 3600, d0 + 12 * 3600) == 0          # 11:45'te başlayan: 12:00'de 15 dk


def test_gun_ici_tahmin(tmp_path):
    cat = wa.Kategorici([])
    rows = []
    for k in range(1, 8):                                       # geçmiş 7 gün: 14–16 arası 120 dk odak
        rows += _blok_satirlari(GUN - dt.timedelta(days=k), 14.0, 16.0)
    rows += _blok_satirlari(GUN - dt.timedelta(days=3), 20.0, 20.5)   # tek gün 30 dk → ortalamada 30/7
    rows += _blok_satirlari(GUN, 9.0, 11.0)                    # bugün 120 dk
    bl = g.odak_bloklari(rows, cat)
    gecerli = g.gecerli_gunler(rows, [GUN - dt.timedelta(days=k) for k in range(1, 8)])
    assert len(gecerli) == 7
    s7 = g.son7_saat(bl, GUN, gecerli)
    assert s7[14] == pytest.approx(60, abs=0.5) and s7[20] == pytest.approx(30 / 7, abs=0.5)
    gi = g.gun_ici(bl, s7, GUN, 16.5, 16.4)
    assert [x["saat"] for x in gi] == [12, 16]
    assert gi[0]["tahmin"] == pytest.approx(120 + 120 + 30 / 7, abs=1)     # bilinen 120 + 14–16 + 20:00
    assert gi[1]["tahmin"] == pytest.approx(120 + 30 / 7, abs=1)
    assert g.gun_ici(bl, s7, GUN, 12.1, 11.9) == []              # 12:00 verisi henüz gelmedi: bekle
    assert len(g.gun_ici(bl, s7, GUN, 12.6, 11.9)) == 1          # yarım saat sonra yine de göster
    # misafir bloğu kalan saatleri sıfırlar
    assert g.gun_ici(bl, s7, GUN, 13, 13, (10.5, 16.5))[0]["kalan"] == pytest.approx(30 / 7, abs=0.5)
    # kısa gün (net aktif < 60) son7'ye girmez
    az = _blok_satirlari(GUN - dt.timedelta(days=1), 14.0, 14.5)
    assert GUN - dt.timedelta(days=1) not in g.gecerli_gunler(az, [GUN - dt.timedelta(days=1)])


def test_sayfada_gun_ici(ortam):
    a = ortam / "activity.jsonl"
    rows = []
    for k in range(1, 8):
        rows += _blok_satirlari(GUN - dt.timedelta(days=k), 14.0, 16.0)
    eski = a.read_text()
    a.write_text("".join(json.dumps(r) + "\n" for r in rows) + eski)
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(12, 40), DEFAULT_TZ))
    assert "12:00 güncel" in html and "16:00 güncel" not in html.split("<details>")[0]
    assert GIZLI not in html


# ------------------------------------------------------------------ SURUM 4: gün içi aktif/dağılma, TabPFN gölgesi, LOOKS
def test_gun_ici_aktif_ve_dagilma():
    """Basit tavan (öğrenilmiş sapma yok): aktif = bugün [0,c) + son7 [c,24); dağılma = dağıtıcı toplamı / aktif."""
    cat = wa.Kategorici([])
    rows = []
    for k in range(1, 8):                                       # geçmiş: 14–16 kitty (120 aktif) + 16–16:30 mpv (30 dağıtıcı)
        gk = GUN - dt.timedelta(days=k)
        rows += _blok_satirlari(gk, 14.0, 16.0) + _blok_satirlari(gk, 16.0, 16.5, "mpv")
    rows += _blok_satirlari(GUN, 9.0, 11.0) + _blok_satirlari(GUN, 11.0, 11.5, "mpv")   # bugün 150 aktif, 30 dağıtıcı
    bl = g.odak_bloklari(rows, cat)
    gec = g.gecerli_gunler(rows, [GUN - dt.timedelta(days=k) for k in range(1, 8)])
    sad = g.saat_aktif_dag(rows, sorted(gec) + [GUN], cat)
    s7_ad = g.son7_aktif_dag(sad, GUN, gec)
    assert sum(s7_ad["aktif"]) == pytest.approx(150, abs=1) and sum(s7_ad["dag"]) == pytest.approx(30, abs=1)
    gi = g.gun_ici(bl, g.son7_saat(bl, GUN, gec), GUN, 16.5, 16.4, None, s7_ad, sad[GUN])
    x12, x16 = gi
    assert x12["aktif"] == pytest.approx(150 + 150, abs=1)          # bugün 150 + son7 12–24 150
    assert x12["dagilma"] == pytest.approx((30 + 30) / 300, abs=0.01)
    assert x16["aktif"] == pytest.approx(150 + 30, abs=1)           # 16:00'dan sonra yalnız 16–16:30
    assert x16["dagilma"] == pytest.approx(60 / 180, abs=0.01)
    # profil yoksa yalnız odak (eski davranış)
    assert "aktif" not in g.gun_ici(bl, g.son7_saat(bl, GUN, gec), GUN, 16.5, 16.4)[0]


def test_sayfada_gun_ici_aktif_dagilma(ortam):
    a = ortam / "activity.jsonl"
    rows = []
    for k in range(1, 8):
        rows += _blok_satirlari(GUN - dt.timedelta(days=k), 14.0, 16.0)
    a.write_text("".join(json.dumps(r) + "\n" for r in rows) + a.read_text())
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(12, 40), DEFAULT_TZ))
    ust, nasil = _ana_ve_nasil(html)
    assert ust.count("12:00 güncel") >= 2                                # odak + net aktif
    assert "12:00 güncel %" in nasil and "12:00 güncel %" not in ust     # dağılma: açıklamasıyla "Nasıl hesaplandı?"da
    assert GIZLI not in html


def _donmus_tabpfn(don, gun, tabpfn, son7):
    don.mkdir(parents=True, exist_ok=True)
    d = {"hedef": gun, "golge": {"tabpfn": {"hedefler": {"odak_dk": {"nokta": tabpfn, "taban": son7}}}}}
    (don / f"{gun}.json").write_text(json.dumps(d))


def test_taze_kume_ciftleri_ve_gecis(tmp_path):
    from cfv_site import tahmin_dondur as td
    don, th = tmp_path / "donmus", tmp_path / "tahmin"
    th.mkdir()
    gunler = [(dt.date(2030, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(70)]
    satir = ["tarih\todak_dk"]
    for i, gg in enumerate(gunler):
        y = 200 + (i % 5) * 10
        satir.append(f"{gg}\t{y}")
        _donmus_tabpfn(don, gg, y + 5, y + 20)                       # TabPFN 15 dk daha yakın
    _donmus_tabpfn(don, "2029-12-31", 0, 0)                          # küme dışı: sayılmaz
    (don / "2030-01-03.json").chmod(0o600)
    (th / "ozellikler.tsv").write_text("\n".join(satir) + "\n2030-03-20\t\n")
    kume = ("2030-01-01", "2030-02-28")
    c = td.taze_ciftler(don, th, "2030-03-20", "odak_dk", kume)
    assert len(c) == 59 and c[0]["tarih"] == "2030-01-01" and c[-1]["tarih"] == "2030-02-28"
    g1 = td.taze_gecis(c)
    assert g1["n"] == 59 and g1["fark"] == pytest.approx(-15) and g1["aralik_95"][1] < 0 and not g1["gecer"]  # 59 < 60
    g2 = td.taze_gecis(td.taze_ciftler(don, th, "2030-03-20", "odak_dk", ("2030-01-01", "2030-03-15")))
    assert g2["n"] == 70 and g2["gecer"]
    # hedef günü ve sonrası, gerçeği olmayan gün alınmaz
    assert len(td.taze_ciftler(don, th, "2030-01-10", "odak_dk", kume)) == 9
    assert td.taze_gecis([])["gecer"] is False
    p = tmp_path / "test_gunleri.json"
    p.write_text(json.dumps({"ileriye_donuk": {"bas": "2026-12-04", "son": "2027-01-31"}}))
    assert td.taze_kume(p) == ("2026-12-04", "2027-01-31", 60) and td.taze_kume(tmp_path / "yok") == td.TAZE_VARSAYILAN
    p.write_text(json.dumps({"ileriye_donuk": {"bas": "2026-12-04", "son": None, "n_hedef": 60}}))
    assert td.taze_kume(p) == ("2026-12-04", None, 60)
    # sonu açık küme: ilk 60 geçerli gün; sonrası alınmaz (küme kapanır)
    acik = td.taze_ciftler(don, th, "2030-03-20", "odak_dk", ("2030-01-01", None, 60))
    assert len(acik) == 60 and acik[-1]["tarih"] == "2030-03-01" and td.taze_gecis(acik)["gecer"]
    assert td.kume_adi(("2026-12-04", None, 60)) == "ileriye_donuk 2026-12-04..n60"


def test_looks_sayaci(tmp_path):
    from cfv_site import tahmin_dondur as td
    p = tmp_path / "LOOKS-canli.jsonl"
    s = dt.datetime(2030, 1, 1, 5, 45, tzinfo=DEFAULT_TZ)
    g_ = {"n": 3, "fark": -1.0, "aralik_95": [-2.0, 0.5], "gecer": False}
    assert td.bakis_yaz(p, "taze", "B4_tabpfn_kalinti", "odak_dk", "2030-01-01", g_, s) == 1
    assert td.bakis_yaz(p, "taze", "B4_tabpfn_kalinti", "odak_dk", "2030-01-02", g_, s) == 2
    assert td.bakis_yaz(p, "taze", "B4_tabpfn_kalinti", "net_aktif_dk", "2030-01-02", g_, s) == 1
    satirlar = [json.loads(x) for x in p.read_text().splitlines()]
    assert [r["bakis"] for r in satirlar] == [1, 2, 1] and satirlar[0]["n"] == 3
    assert p.stat().st_mode & 0o777 == 0o600


def test_birincil_tabpfn_yalniz_taze_gecerse(tmp_path):
    from cfv_site import tahmin_dondur as td
    lg = {h: {"nokta": 999.0, "mae": {"model": 1.0}, "mae_son15": {}, "cv_gun": 38} for h in td.HEDEFLER}
    d = {"hedef": "2029-06-01", "hedefler": lg, "agirlik": {"secim": {h: "duz" for h in td.HEDEFLER}},
         "yarin_ozellik": {"son7_odak": 200.0, "son7_aktif": 400.0, "son7_dagilma": 0.1}}
    tp = {"hedefler": {h: {"nokta": v, "taban": t} for h, v, t in
                       (("odak_dk", 230.0, 200.0), ("net_aktif_dk", 410.0, 400.0), ("dagilma_payi", 0.12, 0.1))}}
    gecmez = {h: {"gecer": False} for h in td.HEDEFLER}
    cv = _cv_dizin(tmp_path, 38, 10)
    b = td.birincil_yap(d, cv, tp, gecmez)
    assert b["birincil"]["yontem"]["odak_dk"] == "son7" and b["golge"]["tabpfn"] == tp
    assert b["hedefler"]["odak_dk"]["nokta"] == 200.0 and b["gecis_tabpfn"] == gecmez
    b2 = td.birincil_yap(d, cv, tp, dict(gecmez, odak_dk={"gecer": True}))
    o = b2["hedefler"]["odak_dk"]
    assert o["yontem"] == "tabpfn_kalinti" and o["nokta"] == 230.0 and o["taban_son7"] == 200.0
    assert o["cv_aralik_10_90"] == pytest.approx([190.0, 270.0])      # son7 aralığı (±40) TabPFN noktasına kaydı
    assert b2["birincil"]["yontem"]["net_aktif_dk"] == "son7"


def test_tabpfn_ozellik_hazirligi():
    """tabpfn_golge.hazirla (stdlib): deney2 ile aynı 9 sütun; taban son7 → dün → son gözlem; hedef satırı eğitime girmez;
    uyku_son7 d−2..d−8 geceleri (güven yüksek/orta)."""
    from cfv_site import tabpfn_golge as tg
    oz = [{"tarih": "2030-01-01", "dow": "1", "son7_odak": "100", "dun_odak": "90", "odak_dk": "120", "hafta_sonu": "0",
           "yer_okul": "1", "tkv_saat": "2", "son_kullanim": "1.5", "gece_pc_dk": "10", "son7_aktif": "",
           "dun_aktif": "300", "net_aktif_dk": "310", "son7_dagilma": "", "dun_dagilma": "", "dagilma_payi": "0.2"},
          {"tarih": "2030-01-02", "dow": "2", "son7_odak": "", "dun_odak": "", "odak_dk": "nan", "son7_aktif": "",
           "dun_aktif": "", "net_aktif_dk": "", "son7_dagilma": "", "dun_dagilma": "", "dagilma_payi": "0.3"},
          {"tarih": "2030-01-05", "dow": "5", "son7_odak": "110", "dun_odak": "130", "odak_dk": "", "son7_aktif": "",
           "dun_aktif": "", "son7_dagilma": "", "dun_dagilma": ""}]
    uyku = [{"gece": "2030-01-03", "süre_sa": "7", "güven": "yüksek"}, {"gece": "2030-01-02", "süre_sa": "5", "güven": "orta"},
            {"gece": "2030-01-01", "süre_sa": "1", "güven": "düşük"}, {"gece": "2030-01-04", "süre_sa": "9", "güven": "yüksek"}]
    H = tg.hazirla(oz, uyku, "2030-01-05")
    o = H["odak_dk"]
    assert o["r"] == [20.0] and o["taban"] == 110.0 and len(o["x"]) == 9 and o["x"][-1] == 110.0
    assert o["x"][0] == 20.0 and o["x"][5] == 6.0                   # dün − son7; uyku (7+5)/2, 4 Oca gecesi hariç
    a = H["net_aktif_dk"]
    assert a["r"] == [10.0] and a["taban"] == 310.0                  # son7/dün yok → son gözlem
    dg = H["dagilma_payi"]
    assert dg["taban"] == 0.3 and len(dg["r"]) == 1                  # ilk gün tabansız: eğitime girmez
    assert tg.hazirla(oz, uyku, "2030-01-06") == {}                  # hedef satırı yok


def test_tahmin_dondur_tabpfn_golge_ve_taze_gecis(tmp_path, monkeypatch):
    """TabPFN ayrı süreçte (sahte betik); çıktısı golge.tabpfn'e; taze kümede önceki donmuş TabPFN tahminleri skorlanır."""
    from cfv_site import tahmin_dondur as td
    v, t = _sahte_betikler(tmp_path)
    sahte = tmp_path / "tabpfn-py"
    sahte.write_text("#!/bin/sh\n"
                     "echo '{\"hedefler\": {\"odak_dk\": {\"nokta\": 170.0, \"taban\": 150.0, \"kalinti\": 20.0, "
                     "\"egitim_n\": 1}}, \"cihaz\": \"cpu\"}' > \"$5\"\n")
    sahte.chmod(0o700)
    kume = tmp_path / "test_gunleri.json"
    kume.write_text(json.dumps({"ileriye_donuk": {"bas": "2029-11-01", "son": "2030-01-31"}}))
    for k, val in (("CFV_VERIM", v), ("CFV_TAHMIN", t), ("CFV_VERIM_PY", sys.executable), ("CFV_TAHMIN_PY", sys.executable),
                   ("CFV_TABPFN_PY", sahte), ("CFV_TAZE_KUME", kume)):
        monkeypatch.setenv(k, str(val))
    don, cal = tmp_path / "donmus", tmp_path / "calisma"
    _donmus_tabpfn(don, "2029-12-01", 205.0, 190.0)                # gerçek 210 (sahte ozellikler.tsv)
    td.main(["--hedef", "2030-01-05", "--donmus", str(don), "--calisma", str(cal)])
    d = json.loads((don / "2030-01-05.json").read_text())
    assert d["golge"]["tabpfn"]["hedefler"]["odak_dk"]["nokta"] == 170.0 and "golge_uyarilar" not in d
    g_ = d["gecis_tabpfn"]["odak_dk"]
    assert g_["n"] == 1 and g_["fark"] == pytest.approx(5 - 20) and not g_["gecer"] and g_["kume"] == ["2029-11-01", "2030-01-31", 60]
    assert d["birincil"]["yontem"]["odak_dk"] == "son7" and d["birincil"]["taze_gun"] == td.TAZE_GUN
    L = [json.loads(x) for x in (don / "LOOKS-canli.jsonl").read_text().splitlines()]
    assert {r["yontem"] for r in L} == {"B4_tabpfn_kalinti", "lightgbm_golge"} and all(r["bakis"] == 1 for r in L)


def test_sayfada_tabpfn_golge(ortam):
    d = _yeni_bicim()
    d["golge"]["tabpfn"] = {"hedefler": {"odak_dk": {"nokta": 240.0, "taban": 200.0}}}
    (ortam / "tahmin" / "donmus" / f"{GUN}.json").write_text(json.dumps(d))
    T = g.tahmin_oku(ortam / "tahmin" / "donmus" / f"{GUN}.json")
    assert [k[0] for k in T["kiyas"]] == ["Son 7 gün (birincil)", "LightGBM (gölge)", "TabPFN (gölge)"]
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(22, 30), DEFAULT_TZ))
    assert "TabPFN" in html and ">+150<" in html                   # 240 − 90


# ------------------------------------------------------------------ font: Türkçe harfler gömülü fontta
TR_HARF = "ğĞşŞİıöÖçÇüÜ"
_CMAP_BETIK = ("import json,sys\nfrom fontTools.ttLib import TTFont\n"
               "print(json.dumps([sorted(TTFont(p).getBestCmap()) for p in sys.argv[1:]]))")


def _cmaplar(yollar: list[Path]) -> list[set[int]]:
    """Her woff2'nin kapsadığı kod noktaları. fontTools .venv'de yoksa onu içeren sistem python3'üyle okunur."""
    import shutil
    import subprocess
    try:
        from fontTools.ttLib import TTFont
        return [set(TTFont(str(p)).getBestCmap()) for p in yollar]
    except ImportError:
        pass
    for py in dict.fromkeys(filter(None, ("/usr/bin/python3", shutil.which("python3")))):
        r = subprocess.run([py, "-c", _CMAP_BETIK, *map(str, yollar)], capture_output=True, text=True)
        if r.returncode == 0:
            return [set(x) for x in json.loads(r.stdout)]
    pytest.skip("fontTools (woff2 desteğiyle) bulunamadı")


def _aralikta(cp: int, ur: str) -> bool:
    for parca in ur.replace(" ", "").split(","):
        a, _, b = parca.removeprefix("U+").partition("-")
        if int(a, 16) <= cp <= int(b or a, 16):
            return True
    return False


def test_gomulu_font_turkce_harfleri_kapsar(tmp_path):
    """Gelecek/gidiş tek dosya sayfalarına latin + latin-ext gömülü; ğ Ğ ş Ş İ (latin-ext) dahil her Türkçe harf,
    unicode-range'i onu içeren yüzün fontunda gerçekten var (tarayıcı yüzü unicode-range'e göre seçer)."""
    import base64
    css = g.sayfa_css()
    yuzler = re.findall(r'base64,([A-Za-z0-9+/=]+)\) format\("woff2"\);unicode-range:([^}]+)\}', css)
    assert len(yuzler) == 2 and "fonts/hanken-grotesk.woff2" not in css
    yollar = []
    for i, (b64, _) in enumerate(yuzler):
        yollar.append(tmp_path / f"y{i}.woff2")
        yollar[-1].write_bytes(base64.b64decode(b64))
    cm = _cmaplar(yollar)
    for h in TR_HARF:
        sec = [i for i, (_, ur) in enumerate(yuzler) if _aralikta(ord(h), ur)]
        assert sec, f"{h} hiçbir unicode-range'de yok"
        assert ord(h) in cm[sec[0]], f"{h} (U+{ord(h):04X}) seçilen yüzün fontunda yok"
