"""Sağlık paneli (/saglik) testleri — tamamen SENTETİK veri."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest

from cfv_site import saglik as sg
from cfv_site.data import NotSynthetic

BUGUN = dt.date(2030, 3, 1)
GIZLI = "GIZLI-YEMEK-ADI-xyz"


def _diet(p: Path, satirlar: list[dict], sentetik: bool = True) -> Path:
    rs = ([{"tip": "meta", "synthetic": True}] if sentetik else []) + satirlar
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rs), encoding="utf-8")
    return p


def _uyku(p: Path, sentetik: bool = True) -> Path:
    bas = ["# synthetic=1"] if sentetik else []
    p.write_text("\n".join(bas + [
        "gece\tuyuma\tuyanma\tsüre_sa\tson_sinyal_türü\tilk_sinyal_türü\tgüven",
        "2030-02-26\t2030-02-26T23:30\t2030-02-27T07:00\t7.50\twa\twa\torta",
        "2030-02-27\t2030-02-28T01:30\t2030-02-28T08:30\t7.00\tfoto\twa\tdüşük",
        "2030-02-28\t2030-02-28T23:00\t2030-03-01T05:30\t6.50\twa\twa\tyüksek",
        "2029-10-01\t2029-10-01T23:00\t2029-10-02T07:00\t8.00\twa\twa\torta",
    ]) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    d = _diet(tmp_path / "diet.jsonl", [
        {"tip": "tarti", "tarih": "2030-01-20", "kg": 81.4, "kosul": "kahve_oncesi", "not": GIZLI},
        {"tip": "tarti", "tarih": "2030-02-25", "kg": 80.0, "kosul": "standart", "not": GIZLI},
        {"tip": "tarti", "tarih": "2030-02-27", "kg": 81.0, "kosul": "kahve_oncesi", "not": ""},
        {"tip": "tarti", "tarih": "2030-02-28", "kg": 79.0, "kosul": "tahmin", "not": ""},
        {"tip": "gun", "tarih": "2030-02-27", "kilo_kg": 81.0, "kilo_kosul": "standart", "kilo_not": GIZLI,
         "kcal": 2000, "bakim_kcal": 2400, "net_kcal": -400, "protein_g": 120, "adim": 8000, "not": GIZLI},
        {"tip": "gun", "tarih": "2030-02-28", "kcal": 2600, "bakim_kcal": 2400, "protein_g": 100},
        {"tip": "ogun", "tarih": "2030-02-28", "ogun": "öğle", "yiyecek": GIZLI, "kcal": 700},
        {"tip": "tarti", "tarih": "2030-02-28", "kg": 9999, "kosul": "standart"},       # aykırı: atılır
    ])
    u = _uyku(tmp_path / "uyku.tsv")
    monkeypatch.setenv("CFV_SITE_DIET", str(d))
    monkeypatch.setenv("CFV_SITE_UYKU", str(u))
    return tmp_path


def test_kilo_kosul_ve_duzeltme(ortam):
    ctx = sg.topla(BUGUN, 90, sentetik_sart=True)
    kilo = {(r["tarih"], r["kosul"]): r["kg"] for r in ctx["kilo"]}
    # aynı tartım tarti + gun'da: tarti kaydının koşulu (kahve öncesi) esas, tek nokta
    assert ("2030-02-27", "kahve_oncesi") in kilo and ("2030-02-27", "standart") not in kilo
    assert all(v < 300 for v in kilo.values())
    k = ctx["kpi"]["kilo"]
    # son gerçek ölçüm 27 Şub kahve öncesi 81.0 → 79.6 (tahmin sayılmaz); 30 gün önce 81.4 → 80.0
    assert k["kg"] == pytest.approx(81.0 - sg.KAHVE_FARK) and k["fark30"] == pytest.approx(-0.4)


def test_kalori_uyku_ozet(ortam):
    ctx = sg.topla(BUGUN, 90, sentetik_sart=True)
    kal = ctx["kpi"]["kalori"]
    assert kal["n"] == 2 and kal["net_kcal"] == pytest.approx((-400 + 200) / 2)   # eksik net: kcal − bakım
    assert kal["protein_g"] == pytest.approx(110)
    u = ctx["kpi"]["uyku"]
    assert u["n"] == 3 and u["sure"] == pytest.approx(7.0)
    assert u["yatis"] == "00:00" and u["kalkis"] == "07:00"        # 23:30, 01:30, 23:00 → gece yarısını aşan ortalama
    assert len(ctx["uyku"]) == 3                                    # 90 gün dışındaki gece yok


def test_sayfa_serbest_metin_yok(ortam):
    html = sg.sayfa(sg.topla(BUGUN, 90, sentetik_sart=True))
    assert GIZLI not in html and "öğle" not in html and "<script" not in html and " style=" not in html
    assert "kahve öncesi" in html and "79,6" in html and "örnek veri" in html
    assert html.count('class="grafik genis"') == html.count('class="grafik dar"') == 4   # kilo, kalori, protein, uyku


def test_sentetik_isareti_yoksa_reddeder(ortam, monkeypatch):
    monkeypatch.setenv("CFV_SITE_DIET", str(_diet(ortam / "gercek.jsonl", [{"tip": "tarti", "tarih": "2030-02-01",
                                                                             "kg": 80, "kosul": "standart"}], False)))
    with pytest.raises(NotSynthetic):
        sg.topla(BUGUN, 90, sentetik_sart=True)
    monkeypatch.setenv("CFV_SITE_DIET", str(ortam / "diet.jsonl"))
    monkeypatch.setenv("CFV_SITE_UYKU", str(_uyku(ortam / "gercek.tsv", False)))
    with pytest.raises(NotSynthetic):
        sg.topla(BUGUN, 90, sentetik_sart=True)
    assert sg.topla(BUGUN, 90, sentetik_sart=False)["kpi"]["uyku"]["n"] == 3   # şart kapalıyken okunur


def test_veri_yoksa_bos_sayfa(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "yok.jsonl"))
    monkeypatch.setenv("CFV_SITE_UYKU", str(tmp_path / "yok.tsv"))
    html = sg.sayfa(sg.topla(BUGUN, 30, sentetik_sart=True))
    assert "sağlık verisi yok" in html


def test_sentetik_uretici(tmp_path, monkeypatch):
    sg.sentetik_uret(tmp_path / "s", seed=3, bugun=BUGUN)
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "s" / "diet.jsonl"))
    monkeypatch.setenv("CFV_SITE_UYKU", str(tmp_path / "s" / "uyku.tsv"))
    ctx = sg.topla(BUGUN, 90, sentetik_sart=True)
    assert ctx["kilo"] and ctx["kalori"] and ctx["uyku"]
    assert {"kahve_oncesi", "standart"} <= {r["kosul"] for r in ctx["kilo"]}
