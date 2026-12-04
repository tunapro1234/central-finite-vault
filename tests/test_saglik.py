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
        {"tip": "gun", "tarih": "2030-02-28", "kilo_kg": 82.6, "kilo_kosul": "bozuk_giyinik", "kilo_not": GIZLI},
        {"tip": "gun", "tarih": "2030-02-27", "kilo_kg": 81.0, "kilo_kosul": "standart", "kilo_not": GIZLI,
         "kcal": 2000, "bakim_kcal": 2400, "net_kcal": -400, "protein_g": 120, "adim": 8000, "not": GIZLI},
        {"tip": "gun", "tarih": "2030-02-28", "kcal": 2600, "bakim_kcal": 2400, "protein_g": 100},
        {"tip": "ogun", "tarih": "2030-02-28", "ogun": "öğle", "yiyecek": GIZLI, "kcal": 700},
        {"tip": "tarti", "tarih": "2030-02-28", "kg": 9999, "kosul": "standart"},       # aykırı: atılır
    ])
    u = _uyku(tmp_path / "uyku.tsv")
    z = tmp_path / "zihin.tsv"
    z.write_text("# synthetic=1\ntarih\ttemalar\tag_sinir\tag_sinir_sebep\tin_sinir\tin_sinir_baglam\n"
                 f"2030-02-27\t{GIZLI}\t3.0\t{GIZLI}\t1.0\t{GIZLI}\n"
                 f"2030-02-28\t{GIZLI}\t5.0\t{GIZLI}\t\t{GIZLI}\n"
                 f"2030-02-26\t{GIZLI}\t42\t{GIZLI}\tx\t{GIZLI}\n", encoding="utf-8")   # aralık dışı / sayı değil: atılır
    monkeypatch.setenv("CFV_SITE_ZIHIN", str(z))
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


def test_kilo_cizgi_disi_kosullar(ortam):
    import re
    ctx = sg.topla(BUGUN, 90, sentetik_sart=True)
    kos = {r["kosul"] for r in ctx["kilo"]}
    assert {"standart", "kahve_oncesi", "bozuk_giyinik", "tahmin"} <= kos
    # en son giyinik (28 Şub) ve tahmin KPI'ya girmez: son gerçek hâlâ 27 Şub kahve öncesi
    assert ctx["kpi"]["kilo"]["tarih"] == "2030-02-27"
    svg = sg.svg_kilo(ctx)
    ana = [r for r in ctx["kilo"] if r["kosul"] not in ("bozuk_giyinik", "tahmin")]
    nokta = re.search(r'class="kilo-cizgi" points="([^"]+)"', svg).group(1).split()
    assert len(nokta) == len(ana) == 3                     # standart + 2 düzeltilmiş kahve öncesi
    assert svg.count('class="nokta-disi"') == 2 and "giyinik (bozuk)" in svg and "çizgiye girmez" in svg
    assert svg.count('class="nokta-kahve"') == 2           # ham kahve öncesi ayrı soluk nokta
    html = sg.sayfa(ctx)
    assert "kahve öncesi −1,4" in html and "giyinik / tahmin" in html and "çizgi dışı" in html
    # standart kıyafetsiz; kahve öncesi kıyafetli + tuvalet öncesi (cfv-diet) — kahve öncesi açıklaması "kıyafetsiz" demez
    assert "(kahve ve tuvalet sonrası, kıyafetsiz)" in html
    kahve = html.split("Kahve öncesi tartımlar", 1)[1].split("</p>", 1)[0]
    assert "kıyafetli, tuvalet öncesi" in kahve and "kıyafetsiz" not in kahve
    assert GIZLI not in html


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
    assert html.count('class="grafik genis"') == html.count('class="grafik dar"') == 5   # kilo, kalori, protein, uyku, sinir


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


def test_sinir_skoru(ortam):
    ctx = sg.topla(BUGUN, 90, sentetik_sart=True)
    assert [(r["tarih"], r["ag"], r["in"]) for r in ctx["ruh"]] == [("2030-02-27", 3.0, 1.0), ("2030-02-28", 5.0, None)]
    assert ctx["kpi"]["sinir"]["ag"] == pytest.approx(4.0) and ctx["kpi"]["sinir"]["in"] == pytest.approx(1.0)
    html = sg.sayfa(ctx)
    assert "Sinir skoru" in html and GIZLI not in html


def test_sinir_sentetik_sarti(ortam, monkeypatch):
    (ortam / "z-gercek.tsv").write_text("tarih\tag_sinir\n2030-02-27\t3\n")
    monkeypatch.setenv("CFV_SITE_ZIHIN", str(ortam / "z-gercek.tsv"))
    with pytest.raises(NotSynthetic):
        sg.topla(BUGUN, 90, sentetik_sart=True)


def test_agirlikli_yuzdelik():
    assert sg._agirlikli_yuzdelik([1, 2, 3], [1, 1, 1], (0.5,)) == [2]
    # yakın gün (ağırlık büyük) medyanı kendine çeker
    assert sg._agirlikli_yuzdelik([5, 9], [1, 9], (0.5,))[0] > 7


def test_uyku_tahmini_ve_geri_test():
    bas = dt.date(2030, 1, 1)
    rs = [{"gece": (bas + dt.timedelta(days=i)).isoformat(),
           "uyuma": f"{(bas + dt.timedelta(days=i + 1)).isoformat()}T0{i % 2}:00", "uyanma": "x",
           "sure_sa": 6.0 if i < 40 else 8.0, "guven": "orta"} for i in range(60)]
    t = sg.uyku_tahmini(rs, bas + dt.timedelta(days=60))
    assert t["gece"] == "2030-03-02" and t["n"] == 60
    assert t["sure"][0] <= t["sure"][1] <= t["sure"][2]
    assert t["sure"][1] > 7.0                      # son 20 gece 8 sa: yarı ömür 21 gün → medyan 8'e yakın
    assert "00:00" <= t["yatis"][1] <= "01:00"      # 00:00/01:00 yatışlar: gece yarısını aşan medyan (18:00 tabanı)
    assert t["n_test"] == 30 and t["mae"] is not None and t["mae_son7"] is not None
    assert sg.uyku_tahmini(rs, bas + dt.timedelta(days=90)) is None      # bayat veri: tahmin yok


def test_sayfada_uyku_tahmini(tmp_path, monkeypatch):
    sg.sentetik_uret(tmp_path / "s", seed=4, bugun=BUGUN)
    for env, ad in (("CFV_SITE_DIET", "diet.jsonl"), ("CFV_SITE_UYKU", "uyku.tsv"), ("CFV_SITE_ZIHIN", "zihin.tsv")):
        monkeypatch.setenv(env, str(tmp_path / "s" / ad))
    ctx = sg.topla(BUGUN, 30, sentetik_sart=True)
    html = sg.sayfa(ctx)
    assert ctx["tahmin"] and ctx["tahmin"]["gece"] == BUGUN.isoformat()     # seed 4: son gece dün
    assert "gecesi tahmini" in html and 'class="tahmin"' in html and ctx["d1"] == BUGUN
