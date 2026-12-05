"""/zaman dönem bantları: albüm tarihlerinden dönem (konu albümü elenir), düzeltme dosyası (ekle/gizle/ad), sağlık
başlığı yok, iki sıraya yerleşim. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

from cfv_site import donemler  # noqa: E402


def _album(bas: str, gun: int, n: int = 20, baslik: str = "Albüm") -> dict:
    d0 = dt.date.fromisoformat(bas)
    return {"baslik": baslik, "tarih": {f"f{i}": (d0 + dt.timedelta(days=gun * i // (n - 1))).isoformat() for i in range(n)}}


class _Store:
    def meta(self):
        return {"first": "2021-03-01", "last": "2026-11-30"}


def test_albumden_donem_konu_albumu_elenir():
    Y = {"y-gezi": _album("2025-07-01", 12, baslik="Yaz gezisi"), "y-yil": _album("2024-09-15", 270, baslik="Bir yıl"),
         "y-konu": _album("2019-01-01", 2000, baslik="Konu"), "y-az": _album("2025-01-01", 3, n=3), "_ic": _album("2025-01-01", 5)}
    A = {p["anahtar"]: p for p in donemler.albumlerden(Y)}
    assert set(A) == {"y-gezi", "y-yil"}
    assert A["y-gezi"]["ad"] == "Yaz gezisi" and "2025-07-01" <= A["y-gezi"]["a"] <= A["y-gezi"]["b"] <= "2025-07-13"


def test_duzeltme_dosyasi_ve_saglik(tmp_path, monkeypatch):
    veri = tmp_path / "data"
    (veri / "processed" / "instagram-v4").mkdir(parents=True)
    (veri / "processed" / "instagram-v4" / "_yapi.json").write_text(json.dumps({
        "y-gezi": _album("2025-07-01", 12, baslik="Yaz gezisi"), "y-gizli": _album("2024-02-01", 30, baslik="Gizlenecek"),
        "y-doktor": _album("2023-05-01", 20, baslik="Doktor kontrolleri"), "y-yil": _album("2024-09-15", 270)}), encoding="utf-8")
    duz = tmp_path / "donemler.json"
    duz.write_text(json.dumps({"gizle": ["y-gizli"], "ad": {"y-yil": "Üni 1"},
                               "ekle": [{"ad": "Hazırlık", "a": "2023-09-25", "b": "2024-06-14", "sira": 0},
                                        {"ad": "bozuk", "a": "x", "b": "2024-01-01"}]}), encoding="utf-8")
    monkeypatch.setenv("CFV_DATA", str(veri))
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(duz))
    donemler._onb.clear()
    D = donemler.donemler(_Store(), False)
    ad = [p["ad"] for p in D]
    assert set(ad) == {"Yaz gezisi", "Üni 1", "Hazırlık"}                  # gizlenen, sağlık ve bozuk yok
    assert all(set(p) == {"ad", "a", "b", "sira"} and p["sira"] in (0, 1) and p["a"] <= p["b"] for p in D)
    S = {p["ad"]: p["sira"] for p in D}
    assert S["Üni 1"] == 0 and S["Hazırlık"] == 0 and S["Yaz gezisi"] == 1


def test_sira_cakisan_kisa_donem_obur_siraya():
    D = donemler._sirala([{"ad": "a", "a": "2024-01-01", "b": "2024-02-20"}, {"ad": "b", "a": "2024-02-01", "b": "2024-02-10"}])
    assert len({p["sira"] for p in D}) == 2                                # çakışan iki dönem aynı sırada değil


def test_sentetik():
    D = donemler.donemler(_Store(), True)
    assert D and all(p["a"] <= p["b"] for p in D) and {p["sira"] for p in D} == {0, 1}
