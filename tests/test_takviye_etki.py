"""cfv.takviye_etki: n-of-1 takviye kıyası (yalnız sentetik veri) + /saglik kartı."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))

from cfv import takviye_etki as te  # noqa: E402
from cfv_site import saglik as sg  # noqa: E402

BUGUN = dt.date(2030, 3, 31)


def _gun(k: int) -> str:
    return (BUGUN - dt.timedelta(days=k)).isoformat()


def _tsv(p: Path, bas: str, satirlar: list[str]) -> Path:
    p.write_text("# synthetic=1\n" + bas + "\n" + "\n".join(satirlar) + "\n", encoding="utf-8")
    return p


def _elle(tmp: Path, olay_gunleri: list[int], saat: str | None = "09:00", yer_olay="OKUL") -> dict:
    """Odak: olay günlerinde 09:30–10:30 (60 dk), diğer günlerde 09:30–09:50 (20 dk) → +2 sa farkı tam 40 dk."""
    ol = set(olay_gunleri)
    diet = [{"tip": "meta", "synthetic": True}] + [
        {"tip": "takviye", "tarih": _gun(k), "saat": saat, "ad": "Takviye X", "doz": 1, "birim": "g"} for k in ol]
    (tmp / "diet.jsonl").write_text("".join(json.dumps(r) + "\n" for r in diet), encoding="utf-8")
    odak, wtg, yer, tel, uyku = [], [], [], [], []
    for k in range(60, -1, -1):
        t = _gun(k)
        bit = "10:30" if k in ol else "09:50"
        odak.append(f"tespit\t{t}\t09:30\t{bit}\t0\t0\tx\t0\t0\th")
        wtg.append(f"{t}\t300")
        # olay günleri hep OKUL; diğer günlerin yarısı EV (baz yalnız OKUL günlerinden seçilmeli)
        yer.append(f"{t}\t{yer_olay if k in ol else ('OKUL' if k % 2 else 'EV')}")
        tel += [f"{t}\t{h:02d}\t{int(k in ol and h == 9)}" for h in range(24)]
        uyku.append(f"{t}\t{t} 23:00\t\t{8.0 if k in ol else 7.0}")
    Y = {"diet": tmp / "diet.jsonl",
         "odak": _tsv(tmp / "o.tsv", "tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin\tdagitici_pay\tw\thost", odak),
         "wt_gun": _tsv(tmp / "g.tsv", "gun\taktif_dk", wtg),
         "yer": _tsv(tmp / "y.tsv", "tarih\tkarar", yer),
         "telefon": _tsv(tmp / "t.tsv", "tarih\tsaat\ttelefon_aktif", tel),
         "uyku": _tsv(tmp / "u.tsv", "gece\tuyuma\tuyanma\tsüre_sa", uyku),
         "uyari": tmp / "yok.json"}
    return Y


def test_baz_ayni_yer_takviyesiz_medyan(tmp_path):
    # 9 olay, 4 ayrı haftaya yayılmış → yeterli
    Y = _elle(tmp_path, [1, 3, 5, 9, 11, 15, 17, 23, 25])
    S = te.hesapla(Y, BUGUN)
    t = S["takviye"][0]
    assert t["n"] == 9 and t["hafta"] >= 3 and t["yeterli"] and t["baz_gevsek"] == 0
    O = t["olcu"]
    assert O["odak_2"]["fark"] == 40.0 and O["odak_2"]["yon"] == "↑"        # 60 − medyan(20)
    assert O["tel_2"]["fark"] == 1.0 and O["tel_8"]["fark"] == 1.0           # 09:00–10:00 aktif saat
    assert O["uyku"]["fark"] == 1.0 and O["yatis"]["yon"] == "="              # aynı yatış saati
    assert O["uyari"]["n"] == 0                                               # uyarı verisi yok → ölçülmez


def test_esik_dolmadan_yalniz_yon(tmp_path):
    S = te.hesapla(_elle(tmp_path, [1, 3, 5]), BUGUN)
    t = S["takviye"][0]
    assert not t["yeterli"] and t["olcu"]["odak_2"]["yon"] == "↑" and t["olcu"]["odak_2"]["fark"] is None


def test_saatsiz_olayda_saat_penceresi_yok(tmp_path):
    t = te.hesapla(_elle(tmp_path, [1, 3, 5], saat=None), BUGUN)["takviye"][0]
    assert t["n_saatli"] == 0 and all(t["olcu"][f"odak_{h}"]["n"] == 0 for h in te.SAATLER)
    assert t["olcu"]["uyku"]["n"] == 3


def test_eski_kayit_yalniz_gun_sonrasi_olculer(tmp_path):
    """kaynak 'eski' (saat yazılmış olsa bile) ve saatsiz olay: pencereler ve aynı gün uyarısı yok; gece + ertesi gün var."""
    Y = _elle(tmp_path, [1, 3, 5])
    Y["uyari"] = tmp_path / "u.json"
    Y["uyari"].write_text(json.dumps({"gonderilen": [{"zaman": f"{_gun(k)}T12:00:00"} for k in range(0, 40)]}))
    assert te.hesapla(Y, BUGUN)["takviye"][0]["olcu"]["uyari"]["n"] == 3      # saatliyken uyarı ölçülür
    rs = [json.loads(x) for x in Y["diet"].read_text().splitlines()]
    for r in rs:
        if r.get("tip") == "takviye":
            r["kaynak"] = "eski"                       # saat "09:00" duruyor ama gün düzeyinde sayılmalı
    Y["diet"].write_text("".join(json.dumps(r) + "\n" for r in rs))
    t = te.hesapla(Y, BUGUN)["takviye"][0]
    assert t["n_saatli"] == 0 and all(t["olcu"][f"tel_{h}"]["n"] == 0 for h in te.SAATLER)
    assert t["olcu"]["uyari"]["n"] == 0 and t["olcu"]["uyku"]["n"] == 3


def test_uyari_gecmisi_birikir(tmp_path):
    p = tmp_path / "u.json"
    p.write_text(json.dumps({"gonderilen": [{"zaman": "2030-03-20T11:00:00"}, {"zaman": "2030-03-20T15:00:00"}]}))
    say, bas = te.uyari_oku(p, {"uyari_gun": {"2030-02-01": 3}, "uyari_bas": "2030-01-15"})
    assert say == {"2030-02-01": 3, "2030-03-20": 2} and bas == "2030-01-15"


def test_oku_sentetik_sart_ve_yaz_600(tmp_path):
    p = tmp_path / "e.json"
    te.yaz({"sentetik": False, "takviye": []}, p)
    assert p.stat().st_mode & 0o777 == 0o600
    assert te.oku(p, sentetik_sart=True) is None and te.oku(p, sentetik_sart=False) is not None


def _sayfa(tmp_path, monkeypatch, etki: dict) -> str:
    p = tmp_path / "etki.json"
    te.yaz(etki, p)
    monkeypatch.setenv("CFV_TAKVIYE_ETKI", str(p))
    for env in ("CFV_SITE_DIET", "CFV_SITE_UYKU", "CFV_SITE_ZIHIN", "CFV_BEDEN"):
        monkeypatch.setenv(env, str(tmp_path / "yok"))
    return sg.sayfa(sg.topla(BUGUN, 30, sentetik_sart=True))


def _olcu(yon, fark, n=3):
    return {o: {"n": n, "yon": yon, "fark": fark} for o in te.OLCULER}


def test_kart_az_veride_yon_ve_n(tmp_path, monkeypatch):
    html = _sayfa(tmp_path, monkeypatch, {"sentetik": True, "takviye": [
        {"ad": "Takviye Q", "n": 3, "n_saatli": 3, "hafta": 1, "yeterli": False, "olcu": _olcu("↑", None)}]})
    kart = html.split("Takviyeden sonra", 1)[1].split("</section>", 1)[0]
    assert "n-of-1 · düşük güven" in kart and "Takviye Q" in kart and "+2 sa" in kart
    assert 'n=3">↑</b>' in kart and " dk" not in kart.split("</details>")[0].split("Kıyas")[0]


def test_kart_yeterli_sayi_gosterir_esit_yalniz_isaret(tmp_path, monkeypatch):
    O = _olcu("↑", 12.0, 9)
    O["tel_2"] = {"n": 9, "yon": "=", "fark": -0.04}
    html = _sayfa(tmp_path, monkeypatch, {"sentetik": True, "takviye": [
        {"ad": "Takviye Q", "n": 9, "n_saatli": 9, "hafta": 4, "yeterli": True, "olcu": O}]})
    assert "n-of-1 · düşük güven" in html and "+12 dk" in html
    assert "−0,0" not in html and "±0,0" not in html


def test_kart_gercek_dosya_sentetik_kipte_okunmaz(tmp_path, monkeypatch):
    html = _sayfa(tmp_path, monkeypatch, {"sentetik": False, "takviye": [
        {"ad": "Takviye Q", "n": 9, "n_saatli": 0, "hafta": 4, "yeterli": True, "olcu": _olcu("↑", 1.0)}]})
    assert "Takviyeden sonra" not in html


def test_sentetik_uretim_kart_dolu(tmp_path):
    sg.sentetik_uret(tmp_path, seed=3, bugun=BUGUN)
    S = te.oku(tmp_path / "takviye-etki.json", sentetik_sart=True)
    assert S and S["sentetik"] and S["takviye"]
    a = next(t for t in S["takviye"] if t["ad"] == "Takviye A")
    assert a["olcu"]["odak_2"]["yon"] == "↑"
