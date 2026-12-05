"""/zaman dönem bantları: albüm tarihlerinden dönem (konu albümü elenir), düzeltme dosyası (ekle/gizle/ad), sağlık
başlığı yok, iki sıraya yerleşim. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import datetime as dt
import json

import pytest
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


def test_ders_serisi_ve_okul_donemleri():
    from cfv_site import donemler as dn
    olay = []
    for i in range(12):                                   # Güz: Pzt 10:00 ders, 12 hafta
        g = dt.date(2026, 9, 28) + dt.timedelta(weeks=i)
        olay += [("Örnek Ders 101", g.isoformat(), "10"), ("Örnek Ders 101", (g + dt.timedelta(days=2)).isoformat(), "10")]
    for i in range(80):                                   # süresiz tekrar (spor) elenir
        olay.append(("Spor", (dt.date(2026, 1, 6) + dt.timedelta(weeks=i)).isoformat(), "10"))
    olay.append(("Hafta sonu", "2026-10-03", "10"))
    olay.append(("[wt] Kod", "2026-10-05", "10"))
    ders = dn.ders_gunleri(olay)
    assert len(ders) == 24 and all(g.weekday() < 5 for g in ders)
    okul = {dt.date(2026, 7, 1) + dt.timedelta(days=d) for d in range(0, 60) if (dt.date(2026, 7, 1) + dt.timedelta(days=d)).weekday() < 3}
    okul |= {dt.date(2026, 3, 2), dt.date(2026, 3, 3)}    # tek hafta: dönem olmaz
    D = dn.okul_tespit(ders, okul)
    assert [p["ad"] for p in D] == ["2026 Yaz", "2026 Güz"]
    assert D[1]["a"] == "2026-09-28" and D[1]["b"] == "2026-12-16" and all(p["sira"] == 0 for p in D)
    assert dn.sezon(dt.date(2027, 1, 10)) == "2026 Güz" and dn.sezon(dt.date(2027, 2, 1)) == "2027 Bahar"
    assert dn._album_ayni("2026 Güz", ["03 · Güz 2026 · şu an"]) and not dn._album_ayni("2025 Güz", ["03 · Güz 2026"])


def test_ekle_yaz_elle_eklenenleri_korur_gizleneni_yazmaz(tmp_path, monkeypatch):
    from cfv_site import donemler as dn
    p = tmp_path / "donemler.json"
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(p))
    p.write_text(json.dumps({"ekle": [{"ad": "Elle", "a": "2026-01-01", "b": "2026-01-20"},
                                      {"ad": "2025 Güz", "a": "2025-09-01", "b": "2025-10-01", "kaynak": "okul-tespit"}],
                             "gizle": ["2026 Yaz"], "ad": {"y-x": "X"}}), encoding="utf-8")
    yeni = dn.ekle_yaz([{"ad": "2026 Güz", "a": "2026-09-28", "b": "2026-12-20", "sira": 0},
                        {"ad": "2026 Yaz", "a": "2026-07-01", "b": "2026-08-18", "sira": 0}])
    d = json.loads(p.read_text(encoding="utf-8"))
    assert [x["ad"] for x in yeni] == ["2026 Güz"]
    assert [x["ad"] for x in d["ekle"]] == ["Elle", "2026 Güz"] and d["ad"] == {"y-x": "X"} and d["gizle"] == ["2026 Yaz"]
    assert oct(p.stat().st_mode & 0o777) == "0o600"
    p.write_text("{bozuk", encoding="utf-8")
    with pytest.raises(ValueError):
        dn.ekle_yaz([])
    assert p.read_text(encoding="utf-8") == "{bozuk"                                  # bozuk dosyanın üzerine yazılmaz


def test_gizle_ekle_adini_da_gizler(tmp_path, monkeypatch):
    from cfv_site import donemler as dn
    p = tmp_path / "donemler.json"
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(p))
    p.write_text(json.dumps({"ekle": [{"ad": "2026 Yaz", "a": "2026-07-01", "b": "2026-08-18", "kaynak": "okul-tespit"},
                                      {"ad": "2026 Güz", "a": "2026-09-28", "b": "2026-12-20", "sira": 0}],
                             "gizle": ["2026 Yaz"]}), encoding="utf-8")
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    dn._onb.clear()

    class St:
        def meta(self):
            return {"first": "2026-01-01", "last": "2026-12-31"}
    assert [x["ad"] for x in dn.donemler(St(), False)] == ["2026 Güz"]


def test_kisa_adlar_sira_no_ve_aciklama_atilir():
    from cfv_site import donemler as dn
    D = dn.kisa_adlar([{"ad": "15 · Okul 1. sınıf · ilk yıl"}, {"ad": "Gezi · deniz"},
                       {"ad": "11 · Takım #1 · ilk robot: üç hafta"}, {"ad": "10 · Takım #1 · ikinci robot, şampiyon"},
                       {"ad": "Düz başlık"}])
    assert [p["ad"] for p in D] == ["Okul 1. sınıf", "Gezi", "Takım #1 · ilk robot", "Takım #1 · ikinci robot", "Düz başlık"]


def test_eklenen_donem_ustte_cizilir(tmp_path, monkeypatch):
    from cfv_site import donemler as dn
    (tmp_path / "processed" / "instagram-v4").mkdir(parents=True)
    tarih = {str(i): (dt.date(2024, 10, 2) + dt.timedelta(days=i * 20)).isoformat() for i in range(11)}
    (tmp_path / "processed" / "instagram-v4" / "_yapi.json").write_text(
        json.dumps({"y-a": {"baslik": "15 · Okul yılı · ilk", "tarih": tarih}}), encoding="utf-8")
    p = tmp_path / "donemler.json"
    p.write_text(json.dumps({"ekle": [{"ad": "2024 Güz", "a": "2024-09-23", "b": "2024-12-19", "sira": 0}]}), encoding="utf-8")
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(p))
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(p))
    dn._onb.clear()

    class St:
        def meta(self):
            return {"first": "2024-01-01", "last": "2025-12-31"}
    assert [x["ad"] for x in dn.donemler(St(), False)] == ["Okul yılı", "2024 Güz"]


def test_albüm_kisa_adla_gizlenir(tmp_path, monkeypatch):
    from cfv_site import donemler as dn
    (tmp_path / "processed" / "instagram-v4").mkdir(parents=True)
    tarih = {str(i): (dt.date(2024, 10, 2) + dt.timedelta(days=i * 20)).isoformat() for i in range(11)}
    (tmp_path / "processed" / "instagram-v4" / "_yapi.json").write_text(
        json.dumps({"y-a": {"baslik": "15 · Okul yılı · ilk", "tarih": tarih}}), encoding="utf-8")
    p = tmp_path / "donemler.json"
    p.write_text(json.dumps({"gizle": ["Okul yılı"]}), encoding="utf-8")
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    monkeypatch.setenv("CFV_SITE_DONEMLER", str(p))
    dn._onb.clear()

    class St:
        def meta(self):
            return {"first": "2024-01-01", "last": "2025-12-31"}
    assert dn.donemler(St(), False) == []
