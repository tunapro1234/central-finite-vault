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


def test_sayfa_aksam_ve_gizlilik(ortam):
    html = g.uret(GUN, dt.datetime.combine(GUN, dt.time(22, 30), DEFAULT_TZ))
    assert "Model 120–180 dk dedi, sen 90 dk yaptın" in html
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
        "    (OUT / 'cv-odak_dk.tsv').write_text(f'tarih\\tgercek\\tmodel\\n2029-12-01\\t210\\t{m}\\n')\n"
        "    (OUT / 'ozellikler.tsv').write_text('tarih\\todak_dk\\n2029-12-01\\t210\\n' + h + '\\t\\n')\n"
        "    mae = {'model': 5.0 if w else 10.0}\n"
        "    (OUT / 'sonuc.json').write_text(json.dumps({'hedef': h, 'hedefler': {k: {'nokta': 2.0 if w else 1.0,\n"
        "        'mae': mae, 'mae_son15': mae} for k in ('odak_dk', 'net_aktif_dk', 'dagilma_payi')},\n"
        "        'cerci_blok_payi': {'odak': 0.3}}))\n"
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
    assert td.main(["--hedef", "2030-01-05", "--donmus", str(don), "--calisma", str(cal)]) == 0
    p = don / "2030-01-05.json"
    d = json.loads(p.read_text())
    assert d["misafir_blok"] is None and d["dondurma"]["kaynak"] == "cfv_site.tahmin_dondur"
    assert d["panel"]["cv_odak"] == [["2029-12-01", 210.0, 205.0]]      # seçilen (ağırlıklı) koşunun CV'si
    assert d["agirlik"]["secim"]["odak_dk"] == "agirlikli" and d["hedefler"]["odak_dk"]["nokta"] == 2.0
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
