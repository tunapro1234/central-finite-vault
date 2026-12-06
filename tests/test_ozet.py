"""Özet ana sayfası (/) ve gerçek veri kapısı testleri — tamamen SENTETİK veri; gerçek dosyaya dokunulmaz."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest

from cfv import db as cdb
from cfv_site import auth as authmod
from cfv_site import ozet
from cfv_site.data import NotSynthetic, Store
from cfv_site.decisions import Decisions, default_path
from cfv_site.server import App

SIMDI = dt.datetime(2030, 3, 6, 15, 30)          # Çarşamba
SIFIR_DK = __import__("re").compile(r"(?<![\d,.])0 dk").search   # "0 dk" (30 dk değil)
SAGLIK_KELIME = ("kg", "kcal", "kalori", "Kilo", "Uyku", "uyku süresi")


def test_sentetik_sayfa_dort_gorsel():
    html = ozet.sayfa(ozet.topla(SIMDI, sentetik=True))
    assert html.count("<h2>") == 7                                   # 6 bölüm + Ayrıntı
    g = html.count('class="grafik genis"')
    assert g == html.count('class="grafik dar"') and g >= 4          # fazla hedefler <details> içinde ayrı çizim
    assert "<script" not in html and " style=" not in html and "örnek veri" in html
    assert 'href="/static/ozet.css"' in html and 'href="/saglik"' in html and 'href="/zaman"' in html


def test_ozet_saglik_sayisi_yok():
    """Sağlık yalnız bağlantı: sayfada sağlık değeri/birimi geçmez (bağlantı kartındaki adlar hariç)."""
    html = ozet.sayfa(ozet.topla(SIMDI, sentetik=True))
    govde = html.replace('<span>kilo, kalori, uyku, sinir skoru</span>', "")
    for k in SAGLIK_KELIME:
        assert k not in govde, k


def test_basliklar_tek_cumle():
    ctx = ozet.topla(SIMDI, sentetik=True)
    n = ozet.normal_gun(ctx)
    for b in (ozet.baslik_bugun(ctx, n), ozet.baslik_hedef(ctx["hedefler"]), ozet.baslik_zaman(ctx),
              ozet.baslik_takvim(ozet.takvim(ctx, n), ctx)):
        assert b and b.endswith(".") and b.count(". ") == 0, b


def test_iyelik():
    assert [ozet.iyelik(n) for n in (1, 2, 3, 4, 5, 6, 9, 10)] == ["1'i", "2'si", "3'ü", "4'ü", "5'i", "6'sı", "9'u", "10'u"]


def test_takvim_bugun_ve_gelecek():
    ctx = ozet.topla(SIMDI, sentetik=True)
    T = ozet.takvim(ctx, ozet.normal_gun(ctx))
    duz = [x for hafta in T for x in hafta]
    assert len(T) == ozet.TAKVIM_HAFTA and all(len(h) == 7 for h in T)
    assert [g for g, t in duz if t == "bugun"] == [SIMDI.date()]
    assert all(g > SIMDI.date() for g, t in duz if t == "gelecek")


@pytest.fixture
def bos_gercek(tmp_path, monkeypatch):
    """Gerçek yükleyici için BOŞ geçici kaynaklar (gerçek yollar asla açılmasın)."""
    for env, ad in (("CFV_DATA", "data"), ("CFV_VERIM", "verim"), ("CFV_ZIHIN", "zihin"), ("CFV_TAHMIN", "tahmin")):
        (tmp_path / ad).mkdir()
        monkeypatch.setenv(env, str(tmp_path / ad))
    monkeypatch.setenv("CFV_AKTIVITE", str(tmp_path / "yok.jsonl"))
    monkeypatch.setenv("CFV_ZIHIN_ETIKET", str(tmp_path / "yok-etiket.jsonl"))
    return tmp_path


def test_gercek_yukleyici_veri_yokken(bos_gercek):
    ctx = ozet.topla(SIMDI, sentetik=False)
    assert ctx["sentetik"] is False and ctx["hedefler"] == []
    html = ozet.sayfa(ctx)
    assert "örnek veri" not in html and "<script" not in html


def test_gercek_yukleyici_saglik_hedefi_atlanir(bos_gercek):
    cfg = bos_gercek / "data" / "config"
    cfg.mkdir()
    (cfg / "hedefler.json").write_text(json.dumps([
        {"ad": "Uyku", "olcu": "uyku_ort_sa", "taban": 6, "hedef": 7.5, "yon": "artir", "birim": "sa", "saglik": True},
        {"ad": "Ders", "olcu": "ders_sa", "taban": 3, "hedef": 6, "yon": "artir", "birim": "sa"},
    ]), encoding="utf-8")
    ads = [h["ad"] for h in ozet.topla(SIMDI, sentetik=False)["hedefler"]]
    assert ads == ["Ders"]


def test_gercek_mod_sifresiz_model_acilmaz(tmp_path, monkeypatch):
    """Gerçek veri modu (sentetik şart kapalı) + şifre dosyası yok → Store.model() hiç açılmaz."""
    monkeypatch.setenv("CFV_SITE_STATE", str(tmp_path / "durum"))
    real = cdb.init_db(tmp_path / "gercek.sqlite")
    s = Store(real, Decisions(tmp_path / "d.sqlite"), require_synthetic=False)
    app = App(s, authmod.Auth())
    assert not app.gercek_acik()
    with pytest.raises(NotSynthetic):
        s.model()
    app.auth.set_password("uzun-sentetik-test-sifresi-42")    # şifre konunca açılır
    assert app.gercek_acik() and s.model() is not None


def test_sentetik_modda_gercek_acik_degil(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_STATE", str(tmp_path / "durum"))
    a = authmod.Auth()
    a.set_password("uzun-sentetik-test-sifresi-42")
    s = Store(cdb.init_db(tmp_path / "x.sqlite"), Decisions(tmp_path / "d.sqlite"), require_synthetic=True)
    assert not App(s, a).gercek_acik()


def test_karar_dosyasi_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_DECISIONS", str(tmp_path / "k.sqlite"))
    assert default_path() == tmp_path / "k.sqlite"
    monkeypatch.delenv("CFV_SITE_DECISIONS")
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    assert default_path() == tmp_path / "data" / "config" / "decisions.sqlite"


# ------------------------------------------------------------------ canlı/etkileşimli katman (ozet_veri)
from cfv_site import ozet_veri as ov


def test_canli_sentetik_bicim():
    d = ov.canli(SIMDI, sentetik=True)
    assert len(d["gercek"]) == len(d["normal"]) == len(d["tahmin"]["egri"]) == ov.N
    kes = int(d["t"] * 4)
    assert all(v is None for v in d["gercek"][kes + 1:]) and d["gercek"][kes] is not None   # şu andan sonrası yok
    assert d["tahmin"]["lo"][-1] <= d["tahmin"]["egri"][-1] <= d["tahmin"]["hi"][-1]
    assert d["baslik"].startswith("Bugün") and d["saat"] == "15:30"


def test_canli_gece_baslik():
    d = ov.canli(SIMDI.replace(hour=3, minute=0), sentetik=True)
    assert "henüz sayılan odak yok" in d["baslik"] and d["odak"] == 0 and not SIFIR_DK(d["baslik"])


def test_gun_detay_sentetik_ve_gelecek():
    d = ov.gun_detay(dt.date(2030, 3, 1), True, simdi=SIMDI)
    assert d["g"] == "2030-03-01" and d["bloklar"] and set(d["kova"]) == {k for k, _, _ in ozet.GRUPLAR}
    assert all(0 <= b["a"] < b["b"] <= 24 and b["ad"] for b in d["bloklar"])
    with pytest.raises(ValueError):
        ov.gun_detay(dt.date(2030, 3, 7), True, simdi=SIMDI)


def test_harita_yalniz_ad_okunur(tmp_path, monkeypatch):
    """Gerçek harita okuyucusu: koordinat + küme ADI; küme notları (uyku içerebilir) hiç taşınmaz."""
    (tmp_path / "sonuc").mkdir()
    (tmp_path / "sonuc" / "gun_koordinat_R.tsv").write_text(
        "\tumap_x\tumap_y\ttip\tguven\n2030-01-01\t1.0\t2.0\t0\t0.9\n2030-01-02\t3.0\t1.0\t1\t0.8\n")
    (tmp_path / "isim.json").write_text(json.dumps({"R": {"0": "ev günü", "0_not": "GIZLI-NOT 8 sa uyku",
                                                          "1": "okul günü", "1_not": "GIZLI-NOT"}}))
    monkeypatch.setenv("CFV_EMBED", str(tmp_path))
    H = ov.harita(False)
    assert H["kumeler"] == ["ev günü", "okul günü"] and [p["c"] for p in H["noktalar"]] == [0, 1]
    assert "GIZLI" not in json.dumps(H, ensure_ascii=False)


def test_veri_gomme_ve_saglik_yok():
    ctx = ozet.topla(SIMDI, sentetik=True)
    v = ov.veri(ctx, ov.canli(SIMDI, True), ov.harita(True, SIMDI.date()))
    assert len(v["gunler"]) >= ov.OYNAT_GUN and v["gunler"][-1]["g"] == "2030-03-05"
    g = ov.gom(v)
    assert "</" not in g and "<" not in g
    assert json.loads(g)["bugun"] == "2030-03-06"
    html = ozet.sayfa(ctx, v)
    assert '<script type="application/json" id="ozet-veri">' in html and 'src="/static/ozet.js"' in html
    for k in ("kg", "kcal", "kalori", "uyku", "sinir"):
        assert k not in g, k


def test_ogrenme_V_tarz_olcusu(tmp_path, monkeypatch):
    """Öğrenme: yalnız gunluk.tsv (sayılar); yoksa boş → hakem eski ölçüye düşer."""
    monkeypatch.setenv("CFV_OGRENME", str(tmp_path))
    assert ozet.ogrenme_V() == {"ogrenme": {}, "ogrenme_son": None}
    (tmp_path / "gunluk.tsv").write_text("gun\togrenme_dk\togrenme_ders_dk\tyarim\n"
                                         "2030-01-01\t40\t70\t\n2030-01-02\t10\t20\t1\n")
    V = ozet.ogrenme_V()
    assert V["ogrenme"]["2030-01-01"]["ogrenme_dk"] == 40.0 and V["ogrenme_son"] == "2030-01-01"


def test_ogrenme_aralik_yalniz_ci90(tmp_path, monkeypatch):
    """Öğrenme kartı aralığı: ozet.json'dan yalnız ci90 sayıları; agent adları (agent_sa) hiçbir çıktıya girmez."""
    monkeypatch.setenv("CFV_OGRENME", str(tmp_path))
    assert ozet.ogrenme_aralik(dt.date(2030, 3, 6)) is None
    (tmp_path / "ozet.json").write_text(json.dumps({"haftalar": {"2030-W10": {
        "ci90_alt_sa": 0.49, "ci90_ust_sa": 3.69, "agent_sa": {"GIZLI-AGENT-ADI": 4.2}}}}))
    assert ozet.ogrenme_aralik(dt.date(2030, 3, 6)) == "büyük olasılıkla 0,5–3,7 sa"
    assert ozet.ogrenme_aralik(dt.date(2030, 3, 13)) is None              # başka hafta


def test_sentetik_hedefte_aralik_satiri():
    ctx = ozet.topla(SIMDI, sentetik=True)
    html = ozet.sayfa(ctx, ov.veri(ctx, ov.canli(SIMDI, True), ov.harita(True, SIMDI.date())))
    assert html.count('class="h-aralik"') == 2 and "büyük olasılıkla" in html   # geniş + dar SVG


# ------------------------------------------------------------------ dil: tek kaynak, nötr sözcük, toplam tutarlı
def test_baslik_hedef_toplam_tum_durumlar():
    """Her durum (veri yok / sınırda / sınır aşıldı dahil) sayılır: cümledeki sayıların toplamı = hedef sayısı."""
    import re
    durumlar = ["hedefte", "sınırda", "ilerliyor", "geride", "geride", "sınır aşıldı", "veri yok", "veri yok", "ilerliyor"]
    hd = [{"durum": d} for d in durumlar]
    b = ozet.baslik_hedef(hd)
    assert b.startswith(f"Bu hafta {len(hd)} hedefin ") and b.endswith("."), b
    sayilar = [int(n) for n in re.findall(r"(\d+)'", b.split("hedefin", 1)[1])]
    assert sum(sayilar) == len(hd), b
    assert sum(n for _, n in ozet.hedef_sayimi(hd)) == len(hd)
    assert "geride" not in b and "için veri yok" in b and "tavanı aştı" in b, b
    assert ozet.baslik_hedef([{"durum": "veri yok"}] * 3) == "Bu hafta hedefler için veri yok."
    assert ozet.baslik_hedef([]) == "Hedef dosyası yok."


def test_tavanli_hedefte_tabanda_denmez():
    """cfv-main 5 Ara: tavanlı (azalt / sınır) hedefte aşım "tavanı aştı" ve uyarı sınıfı; "tabanda" yalnız artır'da."""
    assert ozet.durum_ad("geride", "azalt") == "tavanı aştı" and ozet.durum_sinif("geride", "azalt") == "asti"
    assert ozet.durum_ad("sınır aşıldı", "sinir") == "tavanı aştı"
    assert ozet.durum_ad("geride", "artir") == "tabanda" and ozet.durum_sinif("geride", "artir") == "kotu"
    hd = [{"durum": "geride", "yon": "azalt"}, {"durum": "geride", "yon": "artir"}, {"durum": "hedefte", "yon": "azalt"}]
    b = ozet.baslik_hedef(hd)
    assert "1'i tavanı aştı" in b and "1'i tabanda" in b, b
    assert "tabanda" not in ozet.baslik_hedef([{"durum": "geride", "yon": "azalt"}])


def test_gun_sayisi_ondaliksiz():
    assert ozet.bicim("ders_ogrenme_45_gun", 0.0) == "0 gün/hf"
    assert ozet.bicim("ders_ogrenme_45_gun", 2.6) == "3 gün/hf"


def test_canli_baslik_ve_grafik_ayni_sayi():
    """Başlıktaki fark = grafiğin fark etiketinin kaynağı (d["fark"]["dk"], tek yuvarlama). Sabah normalin altı
    söylenmez, sayılan odak yokken "0 dk … altında" yazılmaz, "geride" hiç yok."""
    for saat in range(0, 24):
        for dk in (0, 20, 40):
            d = ov.canli(SIMDI.replace(hour=saat, minute=dk), sentetik=True)
            b, f = d["baslik"], d["fark"]
            assert "geride" not in b and "gerisinde" not in b, b
            if f:
                assert isinstance(f["dk"], int) and ov.fark_metni(f) in b, (b, f)
                assert f["ayni"] == (abs(f["dk"]) < ozet.AYNI_DK)
                if f["dk"] < 0:
                    assert d["t"] >= ozet.BASLANGIC_SAAT, b
            if d["odak"] < 1:
                assert f is None and not SIFIR_DK(b), b
            if d["t"] < ozet.BASLANGIC_SAAT:
                assert "altında" not in b, b


def test_sayfada_geride_ve_saat_kisaltmasi_yok():
    import re
    for saat in (6, 9, 15, 22):
        simdi = SIMDI.replace(hour=saat)
        ctx = ozet.topla(simdi, sentetik=True)
        v = ov.veri(ctx, ov.canli(simdi, True), ov.harita(True, simdi.date()))
        html = ozet.sayfa(ctx, v)
        assert "geride" not in html and "gerisinde" not in html, saat
        assert not re.search(r">\d+s<", html), saat                       # eksen "6s" değil "6 sa"
        assert not re.search(r"\d+[.,]\d+ gün/hf", html), saat           # gün sayısı ondalıksız
        assert '<link rel="stylesheet" href="/static/tokens.css">' in html
        assert html.index("/static/tokens.css") < html.index("/static/ozet.css")
    svg = ozet.svg_bugun(ctx, ozet.normal_gun(ctx), 600, "genis")
    assert re.search(r">\d+ sa<", svg) and not re.search(r">\d+s<", svg)


def test_ozet_css_hex_yok_ve_js_sahte_animasyon_yok():
    import re
    st = Path(ozet.__file__).parent / "static"
    css = (st / "ozet.css").read_text()
    assert not re.findall(r"#[0-9a-fA-F]{3,6}\b", css)                # renkler tokens.css değişkenleri
    js = (st / "ozet.js").read_text()
    for k in ("IntersectionObserver", "sayarakYaz", "'bekle'", "'geride'", "gerisinde"):
        assert k not in js, k
    assert "prefers-reduced-motion" in js


def test_gercek_V_yer_zihinden_tamamlanir(tmp_path, monkeypatch):
    """Site, hakem.yukle gibi verimde yeri olmayan günü zihin yerinden tamamlar (okul hedefi 'veri yok' kalmasın)."""
    z = tmp_path / "zihin"
    z.mkdir()
    (z / "gunluk.tsv").write_text("tarih\tyer\tders_dk\n2030-03-04\tOKUL\t10\n2030-03-05\tEV\t5\n", encoding="utf-8")
    for k, v in (("CFV_DATA", tmp_path / "data"), ("CFV_VERIM", tmp_path / "verim"), ("CFV_ZIHIN", z),
                 ("CFV_OGRENME", tmp_path / "og"), ("CFV_ZIHIN_ETIKET", tmp_path / "yok.jsonl")):
        monkeypatch.setenv(k, str(v))
    from cfv import hakem
    assert ozet.hedef_sayimi is hakem.hedef_sayimi                       # tek sınıflama
    assert ozet.gercek_V(dt.date(2030, 3, 6))["yer"] == {"2030-03-04": "OKUL", "2030-03-05": "EV"}
