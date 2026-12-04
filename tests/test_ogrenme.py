"""cfv.ogrenme: konuşma tarzı sınıflaması, 30 dk parçalar, öğreten agent öncülü (ağaç), laptop tahmini, haftalık özet,
güven aralığı, ayrık hafta doğrulaması ve çıktıda HAM METİN OLMAMASI.

Tüm veri SENTETİK (2030); agent adları uydurma. Embedding (bge-m3) testte çalıştırılmaz; sınıflayıcı yalnız
scikit-learn varsa küçük rastgele vektörlerle denenir.
"""

from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from cfv import ogrenme as og

GIZLI = "GIZLIMETIN-7Q"          # hiçbir çıktı dosyasında görünmemeli


def tur(ts: str, agent: str, metin: str, dk: float = 2.0, kova: str = "URETIM", neden: str = "net") -> dict:
    return {"ts": ts, "gun": ts[:10], "agent": agent, "kok": agent.split("-")[0], "dk": dk, "kova": kova,
            "neden": neden, "krk": len(metin), "metin": metin}


AGAC = {"ogretmen-main": None, "ogretmen-alt": "ogretmen-main", "is-main": None, "is-alt": "is-main"}
CFG = {"ogretici": ["ogretmen-main", "dizustu-hoca"], "ogretici_desen": [], "oncul": 0.75, "ayrik_hafta": None}


def agac() -> og.Agac:
    return og.Agac(AGAC, CFG["ogretici"])


# ------------------------------------------------------------------------------------------- kurallar
def test_kural_puani_ogrenme_ve_yonetme():
    assert og.kural_puani("bu türev neden böyle, bana anlatır mısın?") > 1.5
    assert og.kural_puani("alt uzay ne demek, farkı ne") > 1.5
    assert og.kural_puani("durum ne, commit at ve deploy et") < -2
    assert og.kural_puani("tamam") < 0
    assert og.kural_puani("şunu yap", "OPERASYON") < og.kural_puani("şunu yap", "OGRENME")


def test_ucuz_ozellikler():
    assert og.emir_mi("siteyi düzelt") and og.emir_mi("bak şuna") and og.emir_mi("listeyi versene")
    assert not og.emir_mi("integral neden böyle çıkıyor")
    assert og.kod_payi("```\nx = 1\n```") > 0.5 and og.kod_payi("merhaba nasılsın") == 0.0
    f = og.ozellik(tur("2030-03-04T10:00:00+03:00", "a", "how does this work?"))
    assert f[0] == 1.0 and f[1] == 1.0 and len(f) == 7 + len(og.KOVA_PUAN)


# ------------------------------------------------------------------------------------------- ağaç / parça
def test_ogretici_ata_zinciri_ve_laptop_oneki():
    a = agac()
    assert a.ogretici("ogretmen-main") == "ogretmen-main"
    assert a.ogretici("ogretmen-alt") == "ogretmen-main"          # alt agent köke (ataya) göre
    assert a.ogretici("is-alt") is None
    assert a.ogretici("dizustu-hoca") == "dizustu-hoca"              # ağaçta yok, listede var
    assert a.ogretici("dizustu-hoca-yan") == "dizustu-hoca"          # ağaçta yok: ön ek
    assert og.Agac({"x": None}, [], [r"^ogret"]).ogretici("ogretici-x") == "ogretici-x"


def test_parcala_30_dk_ve_agent_ayri():
    P = [tur("2030-03-04T10:00:00+03:00", "a", "x"), tur("2030-03-04T10:10:00+03:00", "b", "y"),
         tur("2030-03-04T10:29:00+03:00", "a", "z"), tur("2030-03-04T10:31:00+03:00", "a", "w")]
    assert og.parcala(P) == [[0, 2], [1], [3]]


def _gun_verisi():
    g = "2030-03-04T"
    return [
        tur(g + "10:00:00+03:00", "ogretmen-alt", "bu teorem neden doğru, ispatı nasıl çıkıyor anlatır mısın?", 10,
            "DERS"),
        tur(g + "10:05:00+03:00", "ogretmen-alt", "anladım, peki örnek soru sor bana", 5, "DERS"),
        tur(g + "11:00:00+03:00", "is-main", "durum ne? commit at, siteyi deploy et " + GIZLI, 20, "REVIEW"),
        tur(g + "11:40:00+03:00", "ogretmen-main", "ders sayfasını güncelle ve listeyi gönder", 6, "DERS"),
    ]


def test_hesapla_kural_yolu_gun_toplami_ve_birlesim():
    H = og.hesapla(_gun_verisi(), agac(), CFG)
    s = {x["agent"]: x for x in H["parcalar"]}
    assert s["ogretmen-alt"]["ogrenme"] and not s["is-main"]["ogrenme"]
    assert not s["ogretmen-main"]["ogrenme"]          # öğreten agentla da olsa iş verme öğrenme değil
    g = H["gunler"]["2030-03-04"]
    assert g["toplam_dk"] == pytest.approx(41) and g["ogrenme_metin_dk"] == pytest.approx(15)
    assert g["ders_dk"] == pytest.approx(21)
    assert g["ogrenme_ders_dk"] == pytest.approx(15 + 6)            # öğrenme ∪ ders (çift sayım yok)
    assert g["ogretici_dk"] == pytest.approx(21)
    assert H["ogretici_ogrenme_payi"] == pytest.approx(15 / 21)


def test_oncul_sinirdaki_parcayi_cevirir():
    P = [tur("2030-03-04T10:00:00+03:00", "x", "peki")]
    s0 = og.parca_sinifla(P, [0], [0.4], 0.0)
    s1 = og.parca_sinifla(P, [0], [0.4], 0.75)
    assert not s0["ogrenme"] and s1["ogrenme"]


def test_laptop_tahmini_ve_hafta_ozeti():
    P = _gun_verisi()
    lap = ({"2030-03-04": 60.0, "2030-03-05": 30.0}, {"2030-03-04": {"lush:dizustu-hoca": 60.0},
                                                      "2030-03-05": {"lush:dizustu-hoca": 30.0}}, "2030-03-05")
    H = og.hesapla(P, agac(), CFG, laptop=lap, yarim={"2030-03-05"})
    pay = 15 / 21
    g = H["gunler"]["2030-03-04"]
    assert g["ogrenme_laptop_dk"] == pytest.approx(60 * pay) and g["ogrenme_dk"] == pytest.approx(15 + 60 * pay)
    w = og.hafta_ozeti(H, "2030-W10")
    assert w["gun"] == 1 and w["kismi"]                               # yarım gün (05) sayılmaz
    assert w["ogrenme_sa"] == pytest.approx((15 + 60 * pay) * 7 / 60, abs=0.01)
    assert w["ogrenme_ders_pay"] == pytest.approx((21 + 60 * pay) / (41 + 60), abs=0.001)
    assert set(w["agent_sa"]) == {"ogretmen-alt", "lush:dizustu-hoca"}
    assert "ci90_alt_sa" not in w                                      # doğrulama yoksa aralık yok


# ------------------------------------------------------------------------------------------- aralık / doğrulama
def test_aralik_sirali_ve_tekrar_uretilebilir():
    d = {"n": 30, "tp": 8, "fp": 2, "fn": 1, "tn": 19}
    a = og.aralik(2.0, 20.0, d)
    assert a == og.aralik(2.0, 20.0, d)
    assert a[1] <= a[0] <= a[2] and a[2] < 22
    assert og.aralik(2.0, 20.0, {}) is None
    assert og.wilson(9, 10)[0] < 0.9 < og.wilson(9, 10)[1] and og.wilson(0, 0) is None


def test_ayrik_hafta_degerlendirmesi():
    P = _gun_verisi()
    H = og.hesapla(P, agac(), CFG)
    et = {og.tur_anahtari(P[0]): 1, og.tur_anahtari(P[1]): 1, og.tur_anahtari(P[2]): 0, og.tur_anahtari(P[3]): 1}
    pemb = [0.9, 0.8, 0.1, 0.2]
    d = og.ayrik_degerlendir(P, pemb, H["parcalar"], H["idx"], et, "2030-W10")
    assert d["tur_n"] == 4 and d["tur_dogru"] == 3
    assert (d["tp"], d["fp"], d["fn"], d["tn"]) == (1, 0, 1, 1) and d["n"] == 3
    assert og.ayrik_degerlendir(P, pemb, H["parcalar"], H["idx"], et, "2030-W11")["n"] == 0
    assert og.ayrik_degerlendir(P, pemb, H["parcalar"], H["idx"], et, None) == {}


def test_siniflayici_ayrik_hafta_egitime_girmez():
    np = pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    rng = np.random.default_rng(0)
    P, et = [], {}
    for k in range(80):
        ogr = k % 2 == 0
        hafta_gunu = "2030-03-04" if k < 70 else "2030-03-11"          # son 10: ayrık hafta (W11)
        r = tur(f"{hafta_gunu}T{8 + k // 10:02d}:{k % 10 * 5:02d}:00+03:00", "a",
                "neden böyle anlat" if ogr else "commit at deploy et", kova="OGRENME" if ogr else "REVIEW")
        P.append(r)
        et[og.tur_anahtari(r)] = int(ogr)
    X = rng.normal(size=(80, 8)).astype("float32")
    p, bilgi = og.tur_olasilik(P, X, et, "2030-W11")
    assert bilgi["kaynak"] == "el etiketi" and bilgi["egitim_tur"] == 70
    assert len(bilgi["_cv"]) == 70 and all(i < 70 for i in bilgi["_cv"])
    assert all((v > .5) == (k % 2 == 0) for k, v in enumerate(p))


# ------------------------------------------------------------------------------------------- uçtan uca / gizlilik
@pytest.fixture
def ortam(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (data / "config" / "ogrenme.json").write_text(json.dumps(CFG))
    (data / "config" / "hedefler.json").write_text(json.dumps({"hedefler": [
        {"ad": "Öğrenme", "olcu": "ogrenme_sa", "taban": 0.7, "hedef": 2.5, "yon": "artir", "birim": "sa/hf"}]}))
    monkeypatch.setenv("CFV_DATA", str(data))
    z = tmp_path / "zihin"
    (z / ".ara").mkdir(parents=True)
    with (z / ".ara" / "etiketli.jsonl").open("w") as fh:
        for r in _gun_verisi():
            fh.write(json.dumps({**r, "saat": 10}) + "\n")
    (z / ".ara" / "bp_status.json").write_text(json.dumps({"agents": [{"name": k, "parent": v}
                                                                       for k, v in AGAC.items()]}))
    (z / "gunluk.tsv").write_text("tarih\tnot\n2030-03-04\t\n")
    monkeypatch.setenv("CFV_ZIHIN", str(z))
    monkeypatch.setenv("CFV_AGENTBOOK", str(tmp_path / "yok.json"))
    return data


def test_sinifla_yazar_600_ve_ham_metin_yok(ortam, capsys):
    assert og.main(["sinifla"]) == 0
    d = ortam / "processed" / "ogrenme"
    for ad in ("parcalar.tsv", "gunluk.tsv", "ozet.json"):
        p = d / ad
        assert (p.stat().st_mode & 0o777) == 0o600
        assert GIZLI not in p.read_text() and "deploy" not in p.read_text()
    assert (d.stat().st_mode & 0o077) == 0
    oz = og.ozet_oku()
    w = oz["haftalar"]["2030-W10"]
    assert oz["hedef"]["hedef"] == 2.5 and w["gun"] == 1
    assert w["ogrenme_sa"] == pytest.approx(15 * 7 / 60, abs=0.01)
    g = og.gunluk_oku()
    assert g["2030-03-04"]["ogrenme_metin_dk"] == pytest.approx(15)
    assert GIZLI not in capsys.readouterr().out


def test_sinifla_dry_run_yazmaz(ortam):
    assert og.main(["sinifla", "--dry-run"]) == 0
    assert not (ortam / "processed" / "ogrenme").exists()


def test_okuyucular_dosya_yoksa_bos(tmp_path):
    assert og.gunluk_oku(tmp_path / "yok.tsv") == {} and og.ozet_oku(tmp_path / "yok.json") == {}
    assert og.config_oku(tmp_path / "yok.json")["ogretici"] == []
