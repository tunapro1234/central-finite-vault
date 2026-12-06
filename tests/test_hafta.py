"""Hafta (sadelik RAPOR §3.4): 3 bölge — başlık cümlesi · tek hedef tablosu (bullet + 12 hafta kıvılcım, deney bir
satır) · 7 gün tablosu. Ayrı panel yok. Yalnız sentetik veri (repo herkese açık)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import re

import pytest

from cfv.timeutil import DEFAULT_TZ
from cfv_site import hafta

SAGLIK = re.compile(r"uyku|kilo|kalori|öfke|ofke|\bkg\b|kcal|tartı|yatış|uyan", re.I)
PER = dt.datetime(2026, 12, 10, 14, 0, tzinfo=DEFAULT_TZ)       # Hafta 50, deney sürüyor


@pytest.fixture
def kdir(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KAYIT_SENTETIK", str(tmp_path / "s"))
    monkeypatch.setenv("CFV_SITE_KAYIT", str(tmp_path / "g"))
    return tmp_path


def _main(h: str) -> str:
    return h.split("<main", 1)[1].split("</main>", 1)[0]


def test_uc_bolge_ayri_panel_yok(kdir):
    m = _main(hafta.sayfa(hafta.topla(PER, True)))
    assert m.count("<h1") == 1 and m.count("<section") == 2
    assert "kutu" not in m and "kart" not in m and "<footer" not in m
    assert not SAGLIK.search(m)


def test_hedef_tablosu_gorunen_bes_hedef_deney_satiri_ve_diger(kdir):
    W = hafta.topla(PER, True)
    m = _main(hafta.sayfa(W))
    tablo = m.split('class="tablo h-hedef"', 1)[1].split("</section>", 1)[0]
    ust, diger = tablo.split('<details class="t-daha"', 1)
    assert ust.count("m-kiv") == hafta.GORUNEN                      # 5 hedef: her biri kıvılcımlı
    assert ust.count("m-bullet") == hafta.GORUNEN
    assert ust.count("t-deney") == 1 and "Öğle molası" in ust     # ana deney tabloda bir satır
    assert diger.count("m-kiv") == len(W["hedefler"]) - hafta.GORUNEN
    assert diger.count("t-deney") == len(W["deneyler"]) - 1


def test_kivilcim_12_hafta_hedef_kesik_son_nokta():
    s = hafta.kivilcim([1.0] * 11 + [2.0], 5.0)
    assert s.count("k-hedef") == 1 and s.count("k-son") == 1
    assert s.split('class="k-cizgi" d="', 1)[1].count("L") == 11
    s = hafta.kivilcim([None] * 5 + [1.0, 2.0, None, 1.0, 1.5, 2.0, None], 3.0)   # boş hafta çizgiyi keser
    assert s.count("k-cizgi") == 2 and "k-son" not in s
    assert "k-cizgi" not in hafta.kivilcim([None] * 12, 3.0)


def test_baslik_sayilari_tabloyla_ayni(kdir):
    W = hafta.topla(PER, True)
    say = {}
    for x in W["hedefler"]:
        say[x["durum"]] = say.get(x["durum"], 0) + 1
    b = W["baslik"]
    assert b.startswith(f"{len(W['hedefler'])} hedefin ")
    if say.get("hedefte", 0) + say.get("sınırda", 0):
        assert f"{say.get('hedefte', 0) + say.get('sınırda', 0)}'" in b
    assert "Böyle giderse" in b                                     # açık hafta


def test_baslik_kapali_hafta_ve_bos():
    hd = [{"ad": "Ders", "olcu": "ders_sa", "deger": 1.0, "taban": 1.5, "hedef": 5.0, "yon": "artir",
           "durum": "geride", "ilerleme": -0.1, "metin": "1,0 sa/hf", "hedef_metin": "5,0 sa/hf"},
          {"ad": "Review payı", "olcu": "review_pay", "deger": 0.1, "taban": 0.2, "hedef": 0.18, "yon": "azalt",
           "durum": "hedefte", "ilerleme": 1.2, "metin": "%10", "hedef_metin": "%18"}]
    b = hafta.baslik(hd, False, 7)
    assert b.startswith("2 hedefin 1'i hedefte") and "En büyük açık ders: 1 sa (hedef 5 sa)." in b
    assert hafta.baslik(hd, True, 0) == "Bu hafta için henüz veri yok."
    assert hafta.baslik([], True, 3) == "Hedef dosyası yok."


def test_deger_birim_bir_kez():
    assert hafta._deger({"deger": 2.4, "metin": "2,4 sa/hf", "hedef_metin": "5,0 sa/hf"}).replace(" ", " ") == "2,4 / 5 sa"
    assert hafta._deger({"deger": 0.17, "metin": "%17", "hedef_metin": "%18"}) == "%17 / %18"
    assert hafta._deger({"deger": None, "metin": "—", "hedef_metin": "%18"}) == "—"


def test_yedi_gun_tablosu(kdir):
    W = hafta.topla(PER, True)
    m = _main(hafta.sayfa(W))
    gun = m.split('class="tablo h-gun"', 1)[1]
    assert gun.count('class="t-satir') == 7
    assert gun.count('href="/gun/2026-12-') == 3 and 'href="/"' in gun          # Pzt–Çar geçmiş, Per bugün
    assert gun.count("t-durgun") == 3 and gun.count("m-bos") == 3                # Cum–Paz gelecek: bağlantısız
    assert [x["tur"] for x in W["gunler"]] == ["gecti"] * 3 + ["bugun"] + ["gelecek"] * 3


def test_yedi_gun_seridi_gunun_kendi_bloklarindan(kdir):
    """cfv-main 5 Ara: mini şerit o günün kendi bloklarından; saatlik toplam = satırdaki odak, günler farklı desen,
    ortak ölçek (en yoğun saat tam boy). Sentetikte de, /gun sayfasıyla aynı bloklar."""
    from cfv_site import kokpit, ozet_veri
    W = hafta.topla(PER, True, hafta="2026-W49")
    G = [x for x in W["gunler"] if x["saatlik"]]
    assert len(G) == 7
    for x in G:
        assert abs(sum(x["saatlik"]) - x["odak"]) <= 2, x["g"]                  # şerit toplamı = gösterilen toplam
        assert abs(ozet_veri._gun_sentetik(dt.date.fromisoformat(x["g"]))["odak"] - x["odak"]) <= 2   # /gun ile aynı
    desen = [tuple(round(v / max(x["saatlik"]), 2) for v in x["saatlik"]) for x in G]
    assert len(set(desen)) == len(desen)                                        # hiçbir iki gün aynı desende değil
    mx = hafta.gun_olcek(W["gunler"])
    h = [float(v) for v in re.findall(r"--h:([\d.]+)", hafta.gun_satir(G[0], mx))]
    assert max(h) <= 1 and max(max(x["saatlik"][6:]) for x in G) == mx
    assert kokpit._mini_gun(G[0]["saatlik"], mx).count("<i ") == 18


def test_hafta_gezinme(kdir):
    W = hafta.topla(PER, True)
    assert W["onceki"] == "/hafta/2026-W49" and W["sonraki"] is None and W["acik"]
    W = hafta.topla(PER, True, hafta="2026-W49")
    assert not W["acik"] and W["sonraki"] == "/hafta" and W["gun_metin"] == "7/7 gün"
    assert all(x["tur"] == "gecti" for x in W["gunler"])
    W = hafta.topla(PER, True, hafta="2026-W47")
    assert W["sonraki"] == "/hafta/2026-W48" and W["deneyler"] == []             # deneyden önceki hafta
    for kotu in ("2026-W51", "2025-W10", "2026-49", "x"):
        with pytest.raises(ValueError):
            hafta.topla(PER, True, hafta=kotu)


def test_deney_noktalari():
    tip = {"2026-12-04": "ev hafta içi", "2026-12-05": "hafta sonu", "2026-12-07": "ev hafta içi",
           "2026-12-08": "okul günü"}
    D = hafta.deneyler(dt.date(2026, 12, 9), tip, {"2026-12-04": 35, "2026-12-07": 52},
                       {"2026-12-04": 60, "2026-12-05": 10})
    og, de, yol = D
    assert og["nokta"] == ["1", "0"] and og["tuttu"] == 1 and og["olculen"] == 2      # yalnız ev günleri
    assert de["nokta"][:2] == ["1", "0"] and de["nokta"][2:] == ["-"] * 3
    assert yol["olcu_yok"] and yol["nokta"] == ["-"]                                   # kayıt okunamadı
    yol = hafta.deneyler(dt.date(2026, 12, 9), tip, {}, {}, {"2026-12-08": 25})[2]
    assert not yol["olcu_yok"] and yol["nokta"] == ["1"] and yol["tuttu"] == 1
    yol = hafta.deneyler(dt.date(2026, 12, 9), tip, {}, {}, {"2026-12-04": 40})[2]       # ev günü sayılmaz
    assert yol["nokta"] == ["0"] and yol["olculen"] == 1
    assert og["sonuc"] == "sonuç 18 Ara" and og["suruyor"]
    assert hafta.deneyler(dt.date(2026, 12, 3), tip, {}, {})[0]["nokta"] == []


def test_slayt_dakikalari_yalniz_gercek_ziyaretci(tmp_path):
    """Deney 1 ölçüsü: sabah yol penceresinde slayt etkinliği olan dakika. Bot, otomasyon, yerel ağ, pencere dışı
    ve başka sitenin /api'si sayılmaz. Uydurma kayıt."""
    kok = tmp_path / "yayin"
    (kok / "abcdefgh1234").mkdir(parents=True)
    (kok / "m").mkdir()
    ios = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"

    def s(ip, zaman, istek, ua=ios, durum=200):
        return f'{ip} - - [{zaman} +0300] "{istek} HTTP/2.0" {durum} 12 "-" "{ua}"'
    satir = [
        s("31.200.10.5", "08/Dec/2026:07:40:01", "GET /abcdefgh1234/"),
        s("31.200.10.5", "08/Dec/2026:07:40:30", "POST /api/e"),          # aynı dakika: bir kez
        s("31.200.10.5", "08/Dec/2026:07:41:05", "POST /api/e"),
        s("31.200.10.5", "08/Dec/2026:07:42:05", "POST /api/olay"),       # başka uç
        s("31.200.10.5", "08/Dec/2026:07:43:05", "GET /m/1.7/deck.js"),   # motor dosyası deste açılışı değil
        s("31.200.10.5", "08/Dec/2026:12:00:00", "GET /abcdefgh1234/"),   # pencere dışı
        s("127.0.0.1", "08/Dec/2026:07:44:00", "GET /abcdefgh1234/"),     # sunucunun kendisi
        s("192.168.1.9", "08/Dec/2026:07:45:00", "GET /abcdefgh1234/"),   # yerel ağ
        s("46.100.20.7", "08/Dec/2026:07:46:00", "GET /abcdefgh1234/", "Mozilla/5.0 (compatible; Googlebot/2.1)"),
        s("46.100.20.7", "08/Dec/2026:07:47:00", "GET /abcdefgh1234/", "Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/131"),
        s("31.200.10.5", "08/Dec/2026:07:48:00", "GET /abcdefgh1234/", durum=404),
        s("31.200.10.5", "09/Dec/2026:08:10:00", "GET /abcdefgh1234/index.html?x=1"),
        s("31.200.10.5", "01/Dec/2026:08:10:00", "GET /abcdefgh1234/"),   # başlangıçtan önce
        "bozuk satır",
    ]
    kayit = tmp_path / "access.log"
    kayit.write_text("\n".join(satir) + "\n")
    hafta._yol_onbellek.clear()
    Y = hafta.slayt_dakikalari(dt.date(2026, 12, 4), str(kayit), str(kok))
    assert Y == {"2026-12-08": 2, "2026-12-09": 1}


def test_hakem_cumlesi_ilk_satirin_ilk_cumlesi():
    md = ("# Hakem 2026-W49\n\nÜretildi: 2026-12-06 · karşılaştırma\n\n"
          "1. **Zaman nereye gitti?** Agent dikkati 30,5 sa/hf (önceki 4 hf 28,0 sa/hf): üretim %40. Hedef: 2 hedefte.\n")
    assert hafta.hakem_cumlesi(md) == "Agent dikkati 30,5 sa/hf (önceki 4 hf 28,0 sa/hf): üretim %40."
    bayat = "1. **Zaman nereye gitti?** VERİ BAYAT: zihin son gün 2026-12-03 (3 gün eksik). [4/7 gün] Agent…\n"
    assert hafta.hakem_cumlesi(bayat).startswith("VERİ BAYAT") and "[4/7" not in hafta.hakem_cumlesi(bayat)
    assert hafta.hakem_cumlesi("") is None and hafta.hakem_cumlesi("# Hakem\n\nbozuk") is None
    assert hafta.hakem_cumlesi("1. **Zaman nereye gitti?** Diyet günlerinde uyku 6 sa.\n") is None   # sağlık sızmaz
    uzun = ("1. **Zaman nereye gitti?** [6/7 gün] Agent dikkati 20,0 sa/hf (önceki 4 hf 19,5 sa/hf): review %24, üretim %20, "
            "meta %17, bürokrasi %7,5, ders+öğrenme %7,0 (1,4 sa/hf). Hedef: 1 hedefte.\n")
    c = hafta.hakem_cumlesi(uzun)
    assert c.startswith("Agent dikkati") and c.endswith("(1,4 sa/hf).")                    # kapsam etiketi atılır
    assert hafta.hakem_kisa(c) == "Agent dikkati 20,0 sa/hf (önceki 4 hf 19,5 sa/hf); en büyük pay review %24."
    assert hafta.hakem_kisa("VERİ BAYAT: zihin son gün 2026-12-03.") == "VERİ BAYAT: zihin son gün 2026-12-03."


def test_hakem_once_oneri_sonra_celiski_sonra_zaman():
    z = "1. **Zaman nereye gitti?** Agent dikkati 20,0 sa/hf (önceki 4 hf 19,5 sa/hf): review %24, üretim %20.\n"
    c = "2. **Hangi metrik hangi hedefle çelişiyor?** En büyük açık: öğrenme 0,1 sa/hf.\n"
    o = "3. **Gelecek hafta tek öneri:** Haftada 2 akşam 19:00–20:00 soru-cevap bloğu: sor, anla. İkinci cümle.\n"
    assert hafta.hakem_cumlesi(z + c + o) == "Haftada 2 akşam 19:00–20:00 soru-cevap bloğu: sor, anla."
    assert hafta.hakem_cumlesi(z + c) == "En büyük açık: öğrenme 0,1 sa/hf."
    assert hafta.hakem_cumlesi(z).startswith("Agent dikkati")
    saglikli = "3. **Gelecek hafta tek öneri:** Uyku saatini 23:00'e çek.\n"
    assert hafta.hakem_cumlesi(z + c + saglikli) == "En büyük açık: öğrenme 0,1 sa/hf."    # sağlık önerisi atlanır
    tablo = "\n## Notlar\n\n3. **Başka bir liste:** Bu seçilmez.\n"
    assert hafta.hakem_cumlesi(z + c + o + tablo).startswith("Haftada 2 akşam")             # ilk 3. madde


def test_hakem_satiri_dosyadan_yoksa_hicbir_sey(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    pzt, bugun = dt.date(2026, 11, 30), dt.date(2026, 12, 2)               # açık hafta (W49), Çarşamba
    assert hafta.hakem_satiri(pzt, bugun, False) is None                   # klasör yok → hiçbir şey
    d = tmp_path / "processed" / "hakem"
    d.mkdir(parents=True)
    (d / "2026-W48.md").write_text("1. **Zaman nereye gitti?** Geçen haftanın cümlesi. İkinci.\n", encoding="utf-8")
    assert hafta.hakem_satiri(pzt, bugun, False) == {"metin": "Geçen haftanın cümlesi.", "tam": "Geçen haftanın cümlesi.",
                                                     "gecen": True}
    (d / "2026-W49.md").write_text("1. **Zaman nereye gitti?** Bu haftanın cümlesi.\n", encoding="utf-8")
    assert hafta.hakem_satiri(pzt, dt.date(2026, 12, 6), False) == {"metin": "Bu haftanın cümlesi.",
                                                                    "tam": "Bu haftanın cümlesi.", "gecen": False}
    assert hafta.hakem_satiri(dt.date(2026, 11, 16), bugun, False) is None  # kapalı hafta, dosyası yok: geriye bakmaz
    W = hafta.topla(dt.datetime(2026, 12, 2, 12, tzinfo=DEFAULT_TZ), sentetik=True)
    assert W["hakem"] and W["hakem"]["gecen"]
    html_ = hafta.sayfa(W)
    assert html_.count('class="h-hakem"') == 1 and "Hakem · geçen hafta" in html_
    assert 'class="h-hakem"' not in hafta.sayfa({**W, "hakem": None})
