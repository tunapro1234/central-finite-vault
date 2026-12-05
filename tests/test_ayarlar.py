"""Ayarlar (sadelik RAPOR §4): şema/beyaz liste, ekle-yalnız tam sürüm, bozuk satır, ayarların davranışa bağlanması
(kabuk, Bugün satırları, tahmin oyunu, mola, kip, bildirim, Hafta hedefleri), hedef istekleri + gece işi, HTTP.
Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import json
import re

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import ayarlar, ayarlar_sayfa, bildirim, gunritmi, hafta, kabuk, kokpit, oneri
from test_faz2 import istek, sunucu  # noqa: F401  (fixture)

PER = dt.datetime(2026, 12, 10, 14, 0, tzinfo=DEFAULT_TZ)


@pytest.fixture
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    monkeypatch.setenv("CFV_SITE_KAYIT", str(tmp_path / "g"))
    monkeypatch.setenv("CFV_SITE_AYARLAR", str(tmp_path / "a"))
    return tmp_path


def _satirlar(p: Path) -> list[dict]:
    return [json.loads(s) for s in p.read_text().splitlines()]


# ------------------------------------------------------------------------------------------- şema
def test_varsayilan_bugunku_kod_sabitleri():
    V = ayarlar.VARSAYILAN
    assert (V["ogle_bas"], V["ogle_bit"]) == oneri.MOLA_PENCERE and V["mola_hedef"] == oneri.MOLA_HEDEF
    assert set(V["odak_isler"]) == set(kokpit.IS) and V["gun_kapanis"] == 4.0
    assert V["mola_bildirim_dk"] == 45 and (V["sessiz_bas"], V["sessiz_bit"]) == (23.5, 6.5)
    assert V["hafta_hedef"] == [] and V["yogunluk"] == "rahat" and V["saglik_sekme"] is True
    assert V["plan_gecikme"] == oneri.PLAN_GECIKME_DK and V["daginik_esik"] == oneri.KURAL4_EN_AZ
    assert V["bildirim_gunluk"] == bildirim.GUNLUK_EN_COK and V["aksam_soru"] is True and V["gunu_anlat"] is True


def test_temizle_beyaz_liste_ve_gecersiz():
    A = ayarlar.temizle({"bilinmeyen": 1, "mola_hedef": 47, "bugun_satir": ["ders", "dun", "dun"]})
    assert "bilinmeyen" not in A and A["mola_hedef"] == 45 and A["bugun_satir"] == ["dun", "ders"]
    assert ayarlar.temizle({"gun_kapanis": 2.4})["gun_kapanis"] == 2.5
    assert ayarlar.temizle({"hafta_hedef": ["review_pay", "ders_sa", "ders_sa"]})["hafta_hedef"] == ["review_pay", "ders_sa"]
    for kotu in ({"yogunluk": "koyu"}, {"mola_hedef": 200}, {"mola_hedef": True}, {"mola_bildirim": 1},
                 {"odak_isler": ["oyun"]}, {"ogle_bas": 14.0, "ogle_bit": 13.0}, {"gun_kapanis": "04:00"},
                 {"hafta_hedef": ["uyku_ort_sa"]}, {"hafta_hedef": ["x"]},
                 {"hafta_hedef": ["ders_sa", "review_pay", "meta_pay", "commit", "not_tik", "uretim_pay"]}):
        with pytest.raises(ValueError):
            ayarlar.temizle(kotu)


def test_ekle_yalniz_tam_surum_ve_degismeyen_eklenmez(kdir):
    p = ayarlar.yol(False)
    assert ayarlar.oku_ayrintili(False) == (ayarlar.VARSAYILAN, None, False)          # dosya yok → varsayılan
    ayarlar.yaz({"mola_hedef": 30}, False, ts=100)
    ayarlar.yaz({"yogunluk": "siki"}, False, ts=200)
    ayarlar.yaz({"yogunluk": "siki"}, False, ts=300)                                 # değişmedi: satır yok
    S = _satirlar(p)
    assert len(S) == 2 and S[1]["ayarlar"]["mola_hedef"] == 30 and set(S[1]["ayarlar"]) == set(ayarlar.SEMA)
    A, ts, bozuk = ayarlar.oku_ayrintili(False)
    assert A["yogunluk"] == "siki" and ts == 200 and not bozuk
    ayarlar.varsayilana("mola_hedef", False, ts=400)
    assert len(_satirlar(p)) == 3 and ayarlar.oku(False)["mola_hedef"] == 40
    assert ayarlar.oku(True) == ayarlar.VARSAYILAN                                   # sentetik ayrı dosya


def test_bozuk_son_satir_onceki_surume_duser(kdir):
    ayarlar.yaz({"mola_bildirim": False}, False, ts=100)
    p = ayarlar.yol(False)
    with p.open("a") as f:
        f.write('{"ts": 200, "ayarlar": {"mola_hedef": 999}}\n{bozuk\n')
    A, ts, bozuk = ayarlar.oku_ayrintili(False)
    assert A["mola_bildirim"] is False and ts == 100 and bozuk
    p.write_text("{bozuk\n")
    assert ayarlar.oku_ayrintili(False) == (ayarlar.VARSAYILAN, None, True)         # bildirim kapalıya düşmez


# ------------------------------------------------------------------------------------------- davranış
def test_kabuk_disli_saglik_sekmesi_ve_siki(kdir):
    h = kabuk.sayfa("x", "<main></main>", "hafta", sentetik=True)
    assert 'class="disli"' in h and 'href="/ayarlar"' in h and h.count('href="/saglik"') == 2
    assert len(re.findall(r'class="sekme[ "]', h)) == 4                                             # dişli 5. sekme değil
    assert '<body class="">' in h
    ayarlar.yaz({"saglik_sekme": False, "yogunluk": "siki"}, True)
    h = kabuk.sayfa("x", "<main></main>", "hafta", sentetik=True)
    assert 'href="/saglik"' not in h and '<body class="siki">' in h
    assert 'href="/saglik"' in kabuk.sayfa("x", "", "saglik", sentetik=True)        # o sayfadayken görünür
    assert 'class="disli etkin"' in kabuk.sayfa("x", "", "ayarlar", sentetik=True)


def test_bugun_satirlari_ayardan(kdir):
    K = kokpit.topla(PER, True)
    m = kokpit.tablo_html(K)
    assert "Dün" in m and "Bu hafta" in m and "satırları düzenle" in kokpit.sayfa(K, "n", "e")
    ayarlar.yaz({"bugun_satir": ["ders"]}, True)
    m = kokpit.tablo_html(kokpit.topla(PER, True))
    assert "Dün" not in m and "Bu hafta" not in m


def test_tahmin_oyunu_kipleri():
    a = dict(t=8.0, odak=0, tahmin=None, gecildi=False, bugun=True)
    assert gunritmi.tahmin_acik(**a) and gunritmi.tahmin_acik(**a, oyun="pazartesi", pazartesi=True)
    assert not gunritmi.tahmin_acik(**a, oyun="pazartesi", pazartesi=False)
    assert not gunritmi.tahmin_acik(**a, oyun="kapali")


def test_mola_penceresi_ve_hedef_ayardan():
    assert oneri.kural2(15.5, "ev hafta içi", "ev", [], 30) is None
    o = oneri.kural2(15.5, "ev hafta içi", "ev", [], 30, pencere=(12.0, 16.0), hedef_dk=60)
    assert o and o["hedef"] == 60


def test_gun_kapanisi_yalniz_kip():
    assert kokpit._mod(3.0, False) == "aksam" and kokpit._mod(4.0, False) == "sabah"
    assert kokpit._mod(3.0, False, 2.0) == "sabah" and kokpit._mod(1.5, False, 2.0) == "aksam"
    assert kokpit._mod(12.0, False, 2.0) == "gun" and kokpit._mod(3.0, True, 2.0) == "kapandi"


def test_bildirim_ayarlari():
    simdi = dt.datetime(2026, 12, 5, 13, 0, tzinfo=DEFAULT_TZ)
    K = {"bugun": True, "odak": 135, "mola": {"mola": 46, "hedef": 40}}
    D = {"sessiz_bit": None, "mola_uzat": 0, "bildirimler": []}
    V = dict(ayarlar.VARSAYILAN)
    assert bildirim.karar(K, D, simdi, V)
    assert bildirim.karar(K, D, simdi, {**V, "mola_bildirim": False}) is None
    assert bildirim.karar(K, D, simdi, {**V, "mola_bildirim_dk": 50}) is None
    assert bildirim.karar(K, D, simdi, {**V, "sessiz_bas": 19.0, "sessiz_bit": 4.0}) is not None
    assert bildirim.karar(K, D, simdi.replace(hour=19, minute=30), {**V, "sessiz_bas": 19.0}) is None


def test_bildirim_gunluk_sinir():
    simdi = dt.datetime(2026, 12, 5, 13, 0, tzinfo=DEFAULT_TZ)
    K = {"bugun": True, "odak": 135, "mola": {"mola": 46, "hedef": 40}}
    eski = simdi.timestamp() - 3 * 3600
    D = {"sessiz_bit": None, "mola_uzat": 0, "bildirimler": [{"ts": eski}]}
    V = dict(ayarlar.VARSAYILAN)
    assert bildirim.karar(K, D, simdi, V)
    assert bildirim.karar(K, D, simdi, {**V, "bildirim_gunluk": 1}) is None
    assert ayarlar.temizle({"bildirim_gunluk": 2})["bildirim_gunluk"] == 2
    with pytest.raises(ValueError):
        ayarlar.temizle({"bildirim_gunluk": 0})


def test_plan_gecikmesi_ve_daginiklik_ayardan():
    plan = [{"id": "p1", "a": 10.0, "b": 12.0, "kat": "Üretim"}]
    kd = [None] * 60
    t = 10.0 + 10 / 60                                     # 10 dk geçti
    assert oneri.kural3(t, plan, kd) is None                # varsayılan 15 dk
    assert oneri.kural3(t, plan, kd, gecikme=10)["kural"] == 3
    assert oneri.sec(t, [], plan=plan, kat_dakikalar=kd, plan_gecikme=10)["kural"] == 3
    D = {"acik": True, "daginik": 6, "dakikalar": "d" * 6 + "o" * 14}
    assert oneri.kural4(D) is None and oneri.kural4(D, esik=6)["kural"] == 4
    assert oneri.sec(13.0, [], D, daginik_esik=6)["kural"] == 4


def test_aksam_sorulari_ve_gunu_anlat_kapatilir(kdir):
    AK = PER.replace(hour=21)
    K = kokpit.topla(AK, True)
    assert K["mod"] == "aksam" and kokpit.sorular_html(K) and kokpit.anlat_html(K)
    assert 'data-ac="sayfa-anlat"' in kokpit.kapanis_html(K)
    ayarlar.yaz({"aksam_soru": False, "gunu_anlat": False}, True)
    K = kokpit.topla(AK, True)
    h = kokpit.sayfa(K, "n", "e")
    assert kokpit.sorular_html(K) == "" and kokpit.anlat_html(K) == ""
    assert 'data-ac="sayfa-anlat"' not in h and 'id="p-sorular"' not in h and "Yarını kur" in h


def test_hafta_gorunen_hedefler_ayardan(kdir):
    W = hafta.topla(PER, True)
    gor, diger = hafta.gorunen_ayir(W["hedefler"], True)
    assert gor == W["hedefler"][:hafta.GORUNEN]
    son = W["hedefler"][-1]["olcu"]
    ayarlar.yaz({"hafta_hedef": [son, "commit_probot"]}, True)                      # veride olmayan atlanır
    gor, diger = hafta.gorunen_ayir(W["hedefler"], True)
    assert [x["olcu"] for x in gor] == [son] and len(diger) == len(W["hedefler"]) - 1
    assert 'href="/ayarlar#hafta_hedef"' in hafta.sayfa(W)


# ------------------------------------------------------------------------------------------- hedef istekleri
def test_hedef_istek_ve_gece_isi(tmp_path, kdir):
    tanim = [{"ad": "Ders", "olcu": "ders_sa", "hedef": 5.0}, {"ad": "Review", "olcu": "review_pay", "hedef": 0.18}]
    r = ayarlar.hedef_istek("ders_sa", 6.2, tanim, False, ts=100)
    assert r == {"ts": 100, "hedef": "ders_sa", "deger": 6.0}
    ayarlar.hedef_istek("review_pay", 0.153, tanim, False, ts=101)
    for o, d in (("uyku_ort_sa", 7.0), ("meta_pay", 0.1), ("ders_sa", 99.0), ("ders_sa", "5")):
        with pytest.raises(ValueError):
            ayarlar.hedef_istek(o, d, tanim, False)
    assert set(ayarlar.bekleyen_istekler(False)) == {"ders_sa", "review_pay"}
    hp = tmp_path / "hedefler.json"
    asil = {"hedefler": [{"ad": "Ders", "olcu": "ders_sa", "hedef": 5.0},
                         {"ad": "Uyku", "olcu": "uyku_ort_sa", "hedef": 7.0, "saglik": True}]}
    hp.write_text(json.dumps(asil))
    ip = ayarlar.yol(False, "ayarlar-istek.jsonl")
    assert [x["sonuc"] for x in ayarlar.uygula(hp, ip, kuru=True, ts=200)] == ["uygulandi", "reddedildi"]
    assert json.loads(hp.read_text()) == asil                                         # kuru: dokunmaz
    sonuc = ayarlar.uygula(hp, ip, ts=200)
    assert [x["islendi"] for x in sonuc] == [100, 101]
    assert json.loads(hp.read_text())["hedefler"][0]["hedef"] == 6.0
    assert json.loads((tmp_path / "hedefler.json.200.onceki").read_text()) == asil   # önceki kalır
    assert ayarlar.bekleyen_istekler(False) == {} and ayarlar.uygula(hp, ip, ts=300) == []
    assert len(_satirlar(ip)) == 4                                                     # hiçbir satır silinmedi


def test_gece_isi_bozuk_istek_reddedilir_cikis_sifir(tmp_path, kdir, capsys):
    hp = tmp_path / "hedefler.json"
    asil = {"hedefler": [{"ad": "Ders", "olcu": "ders_sa", "hedef": 5.0}]}
    hp.write_text(json.dumps(asil))
    ip = tmp_path / "istek.jsonl"
    ip.write_text("5\nbozuk\n" + "\n".join(json.dumps(x) for x in (
        {"ts": 1, "hedef": "ders_sa", "deger": "6"}, {"ts": 2, "hedef": "ders_sa", "deger": True},
        {"ts": 3, "hedef": ["x"], "deger": 1}, {"ts": 4, "hedef": "ders_sa", "deger": -1},
        {"ts": 5, "hedef": "ders_sa", "deger": 6.5})) + "\n")
    assert ayarlar.main(["uygula", "--hedefler", str(hp), "--istek", str(ip)]) == 0
    sonuc = json.loads(capsys.readouterr().out)
    assert [x["sonuc"] for x in sonuc] == ["reddedildi"] * 4 + ["uygulandi"]
    assert json.loads(hp.read_text())["hedefler"][0]["hedef"] == 6.5


def test_etiketler_ogle_molasi_ve_tavan(kdir):
    m = ayarlar_sayfa.sayfa(True, PER)
    assert "Öğle molası bu kadar sürünce" in m and "Aralıksız odak" not in m
    for h in ayarlar_sayfa.hedef_tanim(True, PER):
        if h.get("yon") in ("azalt", "sinir"):
            blok = m.rsplit(f">{h['ad']}<", 1)[1][:200]           # Hedefler satırı (çip listesi önce gelir)
            assert "haftalık tavan" in blok, h["ad"]


# ------------------------------------------------------------------------------------------- sayfa + HTTP
def test_sayfa_gruplar_saglik_degeri_yok(kdir):
    from test_faz2 import SAGLIK
    h = ayarlar_sayfa.sayfa(True, PER)
    m = h.split("<main", 1)[1].split("</main>", 1)[0]
    for g in ("Görünüm", "Gün ritmi", "Odak", "Bildirim", "Hedefler", "Veri ve oturum"):
        assert f">{g}<" in m
    for k in ("yogunluk", "bugun_satir", "tahmin_oyunu", "mola_bildirim", "sessiz", "ogle", "odak_isler",
              "saglik_sekme", "hafta_hedef", "gun_kapanis", "aksam_soru", "gunu_anlat", "plan_gecikme",
              "daginik_esik", "bildirim_gunluk"):
        assert f'id="{k}"' in m
    assert not SAGLIK.search(m.replace("Sağlık sekmesi", "")) and "kart" not in m
    assert m.count('class="vars"') == m.count('class="vars" ') and " hidden>" in m      # varsayılandayken gizli
    assert 'action="/logout"' in m and "hepsi varsayılan" in m


def test_http_ayarlar(sunucu):  # noqa: F811
    port, cerez = sunucu
    org = f"http://127.0.0.1:{port}"
    J = {"Cookie": cerez, "Content-Type": "application/json", "Origin": org}
    r, b = istek(port, "GET", "/ayarlar", None, {"Cookie": cerez})
    assert r.status == 200 and "Ayarlar" in b.decode() and "script-src 'self'" in r.getheader("Content-Security-Policy")
    assert istek(port, "POST", "/api/ayarlar", {"ayar": {"yogunluk": "siki"}},
                 {"Cookie": cerez, "Content-Type": "application/json"})[0].status == 403          # Origin yok
    r, b = istek(port, "POST", "/api/ayarlar", {"ayar": {"yogunluk": "siki", "mola_hedef": 50}}, J)
    d = json.loads(b)
    assert r.status == 200 and d["ayarlar"]["yogunluk"] == "siki" and d["son"].startswith("son değişiklik")
    assert istek(port, "POST", "/api/ayarlar", {"ayar": {"x": 1}}, J)[0].status == 400
    assert istek(port, "POST", "/api/ayarlar", {"ayar": {"mola_hedef": 500}}, J)[0].status == 400
    r, b = istek(port, "POST", "/api/ayarlar", {"varsayilan": ["yogunluk"]}, J)
    assert json.loads(b)["ayarlar"]["yogunluk"] == "rahat" and json.loads(b)["ayarlar"]["mola_hedef"] == 50
    r, b = istek(port, "POST", "/api/ayarlar", {"hedef": "ders_sa", "deger": 6}, J)
    assert r.status == 200 and json.loads(b)["istek"]["deger"] == 6.0
    assert istek(port, "POST", "/api/ayarlar", {"hedef": "uyku_ort_sa", "deger": 7}, J)[0].status == 400
    from cfv_site import kayit
    olay = [json.loads(s) for s in kayit.olcum_yolu(True).read_text().splitlines()]
    assert {o["eylem"] for o in olay} >= {"ayar_yogunluk", "ayar_mola_hedef", "ayar_hedef"}
    assert all(set(o) <= {"ts", "yol", "eylem"} for o in olay)                       # değer yazılmaz
    r, b = istek(port, "GET", "/hafta", None, {"Cookie": cerez})
    assert '<body class="">' in b.decode()
