"""Keşif (sadelik RAPOR §3.5): 6 karo → 3 canlı satır (Arşiv · Kaynaklar · Model karnesi). Gidiş ve Eski Özet kalktı.
Kaynak sayısı veri haritası dosyasından, "durmuş" yalnız durum dosyası varsa. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import json
import re

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import kesif, kokpit, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)
BUGUN = dt.date(2026, 12, 5)


@pytest.fixture
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    monkeypatch.setenv("CFV_SITE_KAYIT", str(tmp_path / "g"))
    return tmp_path


@pytest.fixture
def store(tmp_path):
    synth.generate(tmp_path / "cfv.sqlite", scale=0.2, seed=3)
    return Store(tmp_path / "cfv.sqlite", Decisions(tmp_path / "dec.sqlite"), require_synthetic=True)


def _main(h: str) -> str:
    return h.split("<main", 1)[1].split("</main>", 1)[0]


def test_uc_satir_karo_yok(kdir, store):
    K = kesif.topla(store, BUGUN, True, False)
    m = _main(kesif.sayfa(K))
    assert m.count('class="t-satir') == 3 and "karo" not in m and "kart" not in m
    for ad, yol in (("Arşiv", "/zaman"), ("Kaynaklar", "/veri"), ("Model karnesi", "/ayrinti/bugun-model-vs-ben.html")):
        assert ad in m and f'href="{yol}"' in m
    assert "Gidiş" not in m and "Eski Özet" not in m and "?eski=1" not in m
    assert 'href="/zaman#eslesmeler"' in m and "eşleşmeyi karara bağla" in m      # eşleşme sayısı tek yerde
    assert m.count("eşleşme") == 1
    assert not SAGLIK.search(m) and "Örnek veri" in m


def test_arsiv_kapsam(store):
    A = kesif.arsiv(store, BUGUN)
    m = store.meta()
    assert A["ilk"] == m["first"] and A["bekleyen"] == m["pending_matches"] and A["toplam"] > 0
    ay0 = dt.date.fromisoformat(m["first"])
    assert len(A["aylar"]) == (BUGUN.year - ay0.year) * 12 + BUGUN.month - ay0.month + 1   # bu aya kadar, boş ay 0
    s = kesif.kapsam([0, 4, 16, 0, 1])
    assert s.count("<rect") == 3 and "k-taban" in s
    assert kesif.kapsam([]) == ""


def test_kaynaklar_sayim_ve_durmus(tmp_path, monkeypatch):
    p = tmp_path / "aylik.json"
    p.write_text(json.dumps({"a": {"2026-12": 5}, "b": {"2026-11": 3}, "c": {"2026-08": 9}, "d": {}, "e": {"2025-01": 0}}))
    monkeypatch.setenv("CFV_SITE_AYLIK", str(p))
    monkeypatch.setenv("CFV_SITE_KAYNAK_DURUM", str(tmp_path / "yok.json"))
    Q = kesif.kaynaklar(BUGUN)
    assert Q["sayi"] == 3 and Q["canli"] == 2 and Q["durmus"] is None                 # durum dosyası yok: tahmin yok
    assert Q["noktalar"] == ["canli", "canli", "eski"]
    (tmp_path / "durum.json").write_text(json.dumps({"kaynaklar": {"c": "durdu", "a": "canli", "b": "tek", "x": "canli"},
                                                    "uretildi": "5 Ara 2026"}))
    monkeypatch.setenv("CFV_SITE_KAYNAK_DURUM", str(tmp_path / "durum.json"))
    Q = kesif.kaynaklar(BUGUN)
    assert Q["durmus"] == 1 and Q["noktalar"] == ["canli", "eski", "durdu"]        # tek = gri; x aylik'te yok: sayılmaz
    (tmp_path / "durum.json").write_text(json.dumps({"kaynaklar": {"c": "durdu", "a": "canli"}}))
    Q = kesif.kaynaklar(BUGUN)
    assert Q["sayi"] == 2 and Q["canli"] == 1                                     # b durum'da yok (veri bekliyor): nokta yok
    monkeypatch.setenv("CFV_SITE_AYLIK", str(tmp_path / "olmayan.json"))
    assert kesif.kaynaklar(BUGUN) is None


def test_model_karnesi_bu_ay(kdir):
    M = kesif.karne(BUGUN, True)
    assert M["ay"] == "Aralık" and M["tahmin_gun"] == 0 and M["noktalar"] == ["yok"] * 4
    for g, dk in ((1, 120), (2, 400), (3, 215)):                     # sentetik model hep 210 dk der
        kokpit.eylem({"tur": "tahmin", "dk": dk}, dt.datetime(2026, 12, g, 7, 30, tzinfo=DEFAULT_TZ), True)
    M = kesif.karne(BUGUN, True)
    assert M["tahmin_gun"] == 3 and M["model"] + M["sen"] <= 3 and len(M["noktalar"]) == 4
    assert M["noktalar"][3] == "yok" and all(x in ("sen", "model", "esit") for x in M["noktalar"][:3])
    m = _main(kesif.sayfa({"sentetik": True, "kapali": False, "arsiv": None, "kaynak": None, "karne": M}))
    assert f"Model {M['model']} – Sen {M['sen']}" in m and "k-lej" in m


def test_sifresiz_gercek_kip_sayi_yok():
    K = kesif.topla(None, BUGUN, False, False)
    m = _main(kesif.sayfa(K))
    assert K["kapali"] and m.count('class="t-satir') == 3 and "giriş şifresi" in m and "bin" not in m
