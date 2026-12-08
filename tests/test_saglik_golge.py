"""(C) Sağlık gölgesi: dünün beslenme/takviye özellikleri YALNIZ "golge.saglik" koşusuna girer (sentetik veri)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))

from cfv import beslenme as bs  # noqa: E402

KOK = Path(__file__).resolve().parents[1]


def _diet(tmp: Path) -> dict:
    rs = [{"tip": "meta", "synthetic": True},
          {"tip": "tarti", "tarih": "2030-01-01", "kg": 80.0, "kosul": "standart"},
          {"tip": "gun", "tarih": "2030-01-02", "kcal": 2000, "protein_g": 100, "adim": None, "bakim_kcal": 2400},
          {"tip": "ogun", "tarih": "2030-01-04", "saat": "12:00", "kcal": 900, "protein_g": 40, "kafein_mg": 80},
          {"tip": "takviye", "tarih": "2030-01-03", "saat": "08:00", "ad": "Takviye Ğ-1", "doz": 1},
          {"tip": "takviye", "tarih": "2030-01-03", "saat": "20:00", "ad": "Takviye Ğ-1", "doz": 1}]
    p = tmp / "d.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rs))
    return bs.diet_oku(p, True)


def test_gunluk_ozellik_eksik_sifir_degil(tmp_path):
    G, anahtar = bs.gunluk_ozellik(_diet(tmp_path), None)
    assert anahtar == ["takviye_g_1"]
    assert G["2030-01-02"]["denge"] == -400 and G["2030-01-02"]["adim"] is None       # bakım cfv-diet'ten
    assert G["2030-01-02"]["takviye_takviye_g_1"] is None             # takviye kaydı başlamadan: bilinmiyor
    assert G["2030-01-03"]["takviye_takviye_g_1"] == 2 and G["2030-01-03"]["kcal"] is None
    assert G["2030-01-04"]["takviye_takviye_g_1"] == 0 and G["2030-01-04"]["kafein_mg"] == 80
    assert G["2030-01-04"]["denge"] is None                           # bakım yok → denge yok (sıfır değil)


def test_gunluk_ozellik_formul_beden_ile(tmp_path):
    beden = {"boy_cm": 180.0, "dogum": dt.date(2000, 1, 2), "cinsiyet": "e"}
    G, _ = bs.gunluk_ozellik(_diet(tmp_path), beden)
    bmr = bs.mifflin_bmr(80.0, 180.0, (dt.date(2030, 1, 2) - dt.date(2000, 1, 2)).days / 365.25, "e")
    assert abs(G["2030-01-02"]["denge"] - (2000 - bmr * bs.PAL_TABAN)) < 1e-6


def test_saglik_ozeti_deger_kopyalamaz():
    from cfv_site import tahmin_dondur as td
    s = {"ozellikler": ["dow", "dun_kcal", "dun_takviye_x"], "egitim_gun": 40,
         "yarin_ozellik": {"dun_kcal": 1234.0},
         "hedefler": {"odak_dk": {"nokta": 200.0, "cv_aralik_10_90": [150, 250], "cv_gun": 20,
                                  "mae": {"model": 90.0, "son7": 80.0, "dun": 1.0}, "mae_son15": {"model": 1, "son7": 2},
                                  "shap_ort_abs": [["dow", 5.0], ["dun_kcal", 2.0]], "gain": {"dow": 1}}}}
    o = td.saglik_ozeti(s)
    assert o["ozellikler"] == ["dun_kcal", "dun_takviye_x"] and o["egitim_gun"] == 40
    h = o["hedefler"]["odak_dk"]
    assert h["mae"] == {"model": 90.0, "son7": 80.0} and h["saglik_shap"] == [["dun_kcal", 2.0]]
    assert "1234" not in json.dumps(o)


def test_saglik_golgesi_duserse_dondurma_surer(tmp_path, monkeypatch):
    from cfv_site import tahmin_dondur as td

    def patla(*a, **k):
        assert k["ek_ortam"]["CFV_TAHMIN_SAGLIK"] == "1"
        raise RuntimeError("model.py çıkış kodu 1")
    monkeypatch.setattr(td, "calistir", patla)
    g, uyari = td.saglik_golgesi(Path("/yok/py"), tmp_path, tmp_path / "cs", {}, "2030-01-05")
    assert g is None and "sağlık gölgesi" in uyari


def test_birincil_ve_bugun_saglik_golgesini_okumaz():
    """Geçiş/birincil yalnız lightgbm + tabpfn; Bugün (gelecek) ve gidis 'saglik' anahtarını hiç okumaz."""
    from cfv_site import tahmin_dondur as td
    assert set(td.GOLGELER) == {"lightgbm", "tabpfn"}
    for f in ("gelecek.py", "gidis.py"):
        kod = (KOK / "src" / "site" / "cfv_site" / f).read_text(encoding="utf-8")
        assert '"saglik"' not in kod and "'saglik'" not in kod and "takviye" not in kod and "kcal" not in kod
    kod = (KOK / "src" / "site" / "cfv_site" / "tahmin_dondur.py").read_text(encoding="utf-8")
    yap = kod.split("def birincil_yap", 1)[1].split("\ndef ", 1)[0]
    assert "saglik" not in yap


def test_model_py_bayraksiz_saglik_okumaz():
    """/srv/cfv/tahmin/model.py (repo dışı) varsa: sağlık yalnız CFV_TAHMIN_SAGLIK=1 iken."""
    p = Path("/srv/cfv/tahmin/model.py")
    if not p.is_file():
        import pytest
        pytest.skip("model.py bu makinede yok")
    kod = p.read_text(encoding="utf-8")
    assert 'SAGLIK = os.environ.get("CFV_TAHMIN_SAGLIK") == "1"' in kod
    assert "if SAGLIK:" in kod and 'meta.get("oz_saglik", [])' in kod
