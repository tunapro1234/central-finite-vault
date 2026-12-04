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
SAGLIK_KELIME = ("kg", "kcal", "kalori", "Kilo", "Uyku", "uyku süresi")


def test_sentetik_sayfa_dort_gorsel():
    html = ozet.sayfa(ozet.topla(SIMDI, sentetik=True))
    assert html.count("<h2>") == 5                                   # 4 görsel + Ayrıntı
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
