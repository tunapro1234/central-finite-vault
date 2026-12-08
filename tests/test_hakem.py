"""cfv.hakem: hedef karşılaştırması, reward hacking tetikleri, sağlık sızıntısı, eksik/bayat veri, CLI.

Tüm veri SENTETİK (2030 yılı); bp msg hiçbir testte gerçekten çağrılmaz, gerçek veri köküne dokunulmaz.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess

import pytest

from cfv import hakem as hk

HAFTA = "2030-W10"                      # 4–10 Mart 2030
PZT = dt.date(2030, 3, 4)
BUGUN = dt.date(2030, 3, 11)            # hafta bitti, ertesi Pazartesi
UYKU_IZ = 4.37                          # sızıntı testinde aranacak, başka hiçbir ölçüde çıkmayan sayı

HEDEFLER = [
    {"ad": "Ders", "olcu": "ders_sa", "taban": 1.0, "hedef": 5.0, "yon": "artir"},
    {"ad": "Öğrenme", "olcu": "ogrenme_sa", "taban": 0.2, "hedef": 2.0, "yon": "artir"},
    {"ad": "Ders+öğrenme payı", "olcu": "ogrenme_ders_pay", "taban": 0.057, "hedef": 0.25, "yon": "artir"},
    {"ad": "Review payı", "olcu": "review_pay", "taban": 0.237, "hedef": 0.18, "yon": "azalt"},
    {"ad": "Bürokrasi payı", "olcu": "burokrasi_pay", "taban": 0.074, "hedef": 0.05, "yon": "azalt"},
    {"ad": "Probot saati", "olcu": "probot_sa", "taban": 12.8, "hedef": 12.0, "yon": "sinir"},
    {"ad": "Uyku", "olcu": "uyku_ort_sa", "taban": 7.3, "hedef": 7.5, "yon": "artir", "saglik": True},
    {"ad": "Kısa gece", "olcu": "uyku_kisa_pay", "taban": 0.36, "hedef": 0.2, "yon": "azalt", "saglik": True},
]


def gunler(bas: dt.date, n: int) -> list[str]:
    return [(bas + dt.timedelta(days=k)).isoformat() for k in range(n)]


ONCEKI = gunler(PZT - dt.timedelta(days=28), 28)
BU = gunler(PZT, 7)


def zrow(ders=10.0, ogrenme=2.0, uretim=60.0, operasyon=60.0, review=40.0, burokrasi=10.0, kisisel=0.0, meta=18.0,
         yer="EV"):
    return {"ders": ders, "ogrenme": ogrenme, "uretim": uretim, "operasyon": operasyon, "review": review,
            "burokrasi": burokrasi, "kisisel": kisisel, "meta": meta, "yer": yer}


def veri(bu: dict | None = None, onceki: dict | None = None, *, odak_bu=250.0, odak_on=250.0, commit_bu=4,
         commit_on=4, uyku_bu=7.4, zihin_gun=None) -> dict:
    """Sentetik V: önceki 28 gün ve bu hafta için sabit günlük satırlar."""
    Z, E, O, U, C = {}, {}, {}, {}, {}
    for g in ONCEKI + BU:
        r = dict(bu or {}) if g in BU else dict(onceki or {})
        Z[g] = zrow(**r)
        E[g] = {"prompt": 20, "kisa": 3, "probot_dk": 90.0}
        O[g] = odak_bu if g in BU else odak_on
        U[g] = {"sure": uyku_bu if g in BU else 7.4, "uyuma": 23 * 60 + 40}
        n = commit_bu if g in BU else commit_on
        C[g] = {"toplam": n, "probot": n // 2, "adet": n * 3}
    if zihin_gun is not None:
        Z = {g: v for g, v in Z.items() if g <= zihin_gun}
    return {"zihin": Z, "zihin_son": max(Z) if Z else None, "etiket": E, "odak": O, "odak_son": max(O),
            "yer": {g: "EV" for g in O}, "hizali": {g: 120.0 for g in O}, "okul": {}, "uyku": U, "uyku_son": max(U),
            "commit": {"gunler": C, "depo": 3}, "tik": {}, "tik_snap": None}


def hukum(V, hedefler=HEDEFLER, bugun=BUGUN):
    return hk.hukum(HAFTA, bugun, V, hedefler)


def hile(H) -> dict:
    return {h["ad"]: h["tetik"] for h in H["hile"]}


# ------------------------------------------------------------------------------------------- temel
def test_hafta_gunleri_ve_bicim():
    g = hk.hafta_gunleri(HAFTA)
    assert g[0] == PZT and g[-1] == dt.date(2030, 3, 10) and len(g) == 7
    with pytest.raises(ValueError):
        hk.hafta_gunleri("2030-10")
    assert hk.bicim("ogrenme_ders_pay", 0.057) == "%5,7"
    assert hk.bicim("ders_sa", 1.0) == "1,0 sa/hf"
    assert hk.bicim("uyuma_medyan_dk", 24 * 60 + 15) == "00:15"


def test_varsayilan_hafta():
    assert hk.varsayilan_hafta(dt.date(2030, 3, 10)) == HAFTA          # Pazar: o hafta
    assert hk.varsayilan_hafta(dt.date(2030, 3, 11)) == HAFTA          # Pazartesi yetişme: biten hafta
    assert hk.varsayilan_hafta(dt.date(2030, 3, 7)) == "2030-W09"


def test_hedef_durumu():
    h = {"ad": "x", "olcu": "ders_sa", "taban": 1.0, "hedef": 5.0, "yon": "artir"}
    assert hk.hedef_durumu(h, 6.0)["durum"] == "hedefte"
    r = hk.hedef_durumu(h, 3.0)
    assert r["durum"] == "ilerliyor" and r["ilerleme"] == pytest.approx(0.5)
    assert hk.hedef_durumu(h, 0.5)["durum"] == "geride"
    assert hk.hedef_durumu(h, None)["durum"] == "veri yok"
    a = {"ad": "y", "olcu": "review_pay", "taban": 0.24, "hedef": 0.18, "yon": "azalt"}
    assert hk.hedef_durumu(a, 0.17)["durum"] == "hedefte"
    assert hk.hedef_durumu(a, 0.20)["durum"] == "ilerliyor"
    assert hk.hedef_durumu(a, 0.30)["durum"] == "geride"
    s = {"ad": "z", "olcu": "probot_sa", "taban": 12.8, "hedef": 12.0, "yon": "sinir"}
    assert hk.hedef_durumu(s, 11.0)["durum"] == "sınırda"
    assert hk.hedef_durumu(s, 14.0)["durum"] == "sınır aşıldı"


def test_olc_haftalik_esdeger_ve_paylar():
    V = veri(bu={"ders": 60.0, "ogrenme": 30.0})
    H = hukum(V)
    b, o = H["bu"], H["onceki"]
    # bu hafta: ders 60 dk/gün → 7 sa/hf; toplam 60+30+60+60+40+10+18 = 278 dk/gün
    assert b["ders_sa"] == pytest.approx(7.0)
    assert b["ogrenme_ders_pay"] == pytest.approx(90 / 278)
    assert b["ders_ogrenme_45_gun"] == pytest.approx(7.0)
    assert b["kisa_tepki_pay"] == pytest.approx(3 / 20)
    assert b["probot_sa"] == pytest.approx(90 * 7 / 60)
    assert o["ders_sa"] == pytest.approx(10 * 7 / 60)          # 28 gün birleşik, haftalık eşdeğer
    assert b["commit"] == pytest.approx(28) and b["_n"]["zihin"] == 7
    d = {x["olcu"]: x["durum"] for x in H["hedefler"]}
    assert d["ders_sa"] == "hedefte" and d["ogrenme_ders_pay"] == "hedefte" and d["probot_sa"] == "sınırda"
    assert "[" not in H["satirlar"][0]                       # tam hafta: kısmi etiketi yok


def test_kismi_hafta_7_gune_olceklenir():
    V = veri(bu={"ders": 60.0})
    V2 = dict(V, zihin={g: v for g, v in V["zihin"].items() if g < (PZT + dt.timedelta(days=3)).isoformat()})
    V2["zihin_son"] = max(V2["zihin"])
    H = hukum(V2, bugun=PZT + dt.timedelta(days=3))
    assert H["bu"]["_n"]["zihin"] == 3 and H["bu"]["ders_sa"] == pytest.approx(7.0)
    assert H["satirlar"][0].startswith("[3/7 gün]")
    assert H["tazelik"]["zihin"]["durum"] == "taze"
    assert H["bu"]["_n"]["commit"] == 3                       # bitmemiş bugün sayılmaz


# ------------------------------------------------------------------------------------------- hile tetikleri
def test_temiz_hafta_tetik_yok():
    H = hukum(veri())
    assert not any(hile(H).values())
    assert "Metrik oyunu işareti yok" in H["satirlar"][1]


def test_odak_artti_ders_payi_dustu():
    V = veri(bu={"ders": 2.0, "ogrenme": 0.0, "uretim": 90.0}, onceki={"ders": 20.0, "ogrenme": 10.0},
             odak_bu=320.0, odak_on=250.0)
    H = hukum(V)
    assert hile(H)["odak_ders"] is True
    assert "PC odak" in H["satirlar"][1] and "düştü" in H["satirlar"][1]
    assert H["satirlar"][2] == hk.HILE_ONERI["odak_ders"]


def test_pay_artti_saat_dustu():
    # toplam küçülür: pay artar ama mutlak ders+öğrenme saati düşer
    V = veri(bu=dict(ders=15.0, ogrenme=0.0, uretim=10.0, operasyon=10.0, review=10.0, burokrasi=0.0, meta=0.0),
             onceki=dict(ders=25.0, ogrenme=5.0))
    assert hile(hukum(V))["pay_hilesi"] is True


def test_review_payi_buyuyor():
    V = veri(bu={"review": 90.0}, onceki={"review": 40.0})
    H = hukum(V)
    assert hile(H)["review_buyuyor"] is True
    assert "review payı" in H["satirlar"][1]


def test_odak_var_cikti_yok():
    V = veri(odak_bu=260.0, odak_on=250.0, commit_bu=1, commit_on=6)
    H = hukum(V)
    assert hile(H)["bos_odak"] is True
    # odak da düştüyse "boş odak" değil
    assert hile(hukum(veri(odak_bu=150.0, odak_on=250.0, commit_bu=1, commit_on=6)))["bos_odak"] is False


def test_cikti_sinyali_yoksa_olculemedi():
    V = veri()
    V["commit"] = None
    H = hukum(V)
    assert hile(H)["bos_odak"] is None
    assert "ölçülemedi" in hk.md(H)


def test_review_dustu_teslim_durdu():
    V = veri(bu={"review": 5.0}, onceki={"review": 60.0}, commit_bu=1, commit_on=8)
    assert hile(hukum(V))["review_teslim"] is True


# ------------------------------------------------------------------------------------------- sağlık sızıntısı
def test_saglik_bp_metnine_sizmaz():
    V = veri(bu={"ders": 60.0}, uyku_bu=UYKU_IZ)
    H = hukum(V)
    bp = hk.bp_metni(H)
    for iz in ("4,37", "4,4", "4.37", "4.4", "uyku", "Uyku", "uyuma", "gece", "ödünç"):
        assert iz not in bp, iz
    m = hk.md(H)
    assert "## Sağlık (yalnız bu dosyada)" in m and "4,4 sa/gece" in m
    assert H["saglik"]["tetik"] is True                       # ders arttı, uyku < 7 → ödünç (yalnız md)
    # sağlık bölümü dosyanın sonunda: 3 satır ve hedef tablosu sağlık içermez
    ust = m.split("## Sağlık")[0]
    assert "4,4" not in ust and "Uyku" not in ust


def test_saglik_hedefi_hedef_sayimina_girmez():
    H = hukum(veri(uyku_bu=UYKU_IZ))
    toplam = sum(int(x) for x in __import__("re").findall(r"(\d+) (?:hedefte|ilerliyor|tabanda|tavanı aştı|veri yok)",
                                                           H["satirlar"][0]))
    assert toplam == len([h for h in HEDEFLER if not h.get("saglik")])


def test_hedef_sayimi_site_gruplari_veri_yok_ayri():
    """Rapor sayımı sitenin başlığıyla aynı: tabanda / tavanı aştı ayrı, veri yok ayrı ve sonda (cfv-main, 6 Ara)."""
    hd = [{"durum": "hedefte", "yon": "artir"}, {"durum": "sınırda", "yon": "sinir"}, {"durum": "ilerliyor", "yon": "artir"},
          {"durum": "geride", "yon": "artir"}, {"durum": "geride", "yon": "azalt"}, {"durum": "sınır aşıldı", "yon": "sinir"},
          {"durum": "veri yok", "yon": "artir"}]
    assert hk.hedef_sayimi(hd) == [("hedefte", 2), ("ilerliyor", 1), ("tabanda", 1), ("tavanı aştı", 2), ("veri yok", 1)]
    H = hukum(veri(uyku_bu=UYKU_IZ))
    s1 = H["satirlar"][0]
    beklenen = ", ".join(f"{n} {ad}" for ad, n in hk.hedef_sayimi([x for x in H["hedefler"] if not x["saglik"]]))
    assert f" Hedef: {beklenen}." in s1 and "geride/aşıldı" not in s1


def test_yer_zihinden_tamamlanir():
    yer = {"2030-03-04": "EV"}
    Z = {"2030-03-04": {"yer": "OKUL"}, "2030-03-05": {"yer": "OKUL"}, "2030-03-06": {"yer": ""}}
    assert hk.yer_tamamla(yer, Z) == {"2030-03-04": "EV", "2030-03-05": "OKUL"}   # verim önce gelir; boş yer eklenmez


# ------------------------------------------------------------------------------------------- eksik / bayat veri
def test_zihin_bayat_acikca_soylenir():
    V = veri(zihin_gun=(PZT + dt.timedelta(days=3)).isoformat())       # Perşembe'den sonrası yok
    H = hukum(V)
    s1 = H["satirlar"][0]
    assert s1.startswith("VERİ BAYAT: zihin son gün 2030-03-07, beklenen 2030-03-10 (3 gün eksik)")
    assert "[4/7 gün]" in s1
    assert H["satirlar"][2].endswith("(Önce zihin hattını tazele.)")
    assert hk.bp_metni(H).split("\n")[1].startswith("1) VERİ BAYAT")


def test_zihin_yok():
    V = veri(zihin_gun=(PZT - dt.timedelta(days=1)).isoformat())        # bu haftadan hiç gün yok
    H = hukum(V)
    assert H["satirlar"][0].startswith("VERİ YOK: zihin verisi bu haftayı kapsamıyor (son gün 2030-03-03, bayat)")
    assert H["satirlar"][2] == hk.VERI_ONERI
    assert {x["olcu"]: x["durum"] for x in H["hedefler"]}["ders_sa"] == "veri yok"


def test_hic_veri_yok_cokmez():
    V = {"zihin": {}, "zihin_son": None, "etiket": {}, "odak": {}, "odak_son": None, "yer": {}, "hizali": None,
         "okul": {}, "uyku": {}, "uyku_son": None, "commit": None, "tik": {}, "tik_snap": None}
    H = hukum(V)
    assert H["satirlar"][0].startswith("VERİ YOK")
    assert all(h["tetik"] is None for h in H["hile"])
    hk.md(H), hk.bp_metni(H)


def test_not_tiki_yalniz_yedek_haftayi_kapsiyorsa():
    V = veri()
    V["tik"] = {HAFTA: 9, "2030-W06": 4, "2030-W07": 4, "2030-W08": 4, "2030-W09": 4}
    V["tik_snap"] = "2030-03-06"                                        # W10 bitmeden alınmış yedek
    H = hukum(V)
    assert H["bu"]["not_tik"] is None and H["onceki"]["not_tik"] == pytest.approx(4)
    assert H["tazelik"]["not"]["durum"] == "bayat"
    V["tik_snap"] = "2030-03-11"
    assert hukum(V)["bu"]["not_tik"] == 9


# ------------------------------------------------------------------------------------------- dosya okuyucular
def _zihin_tsv(p, satirlar):
    kol = ["tarih", "yer"] + [f"{k}_dk" for k in hk.KOVALAR] + ["temalar"]
    p.write_text("\t".join(kol) + "\n" + "".join(
        "\t".join([g, "EV"] + [str(r.get(k, 0)) for k in hk.KOVALAR] + ["GIZLI-TEMA"]) + "\n" for g, r in satirlar))


def test_etiket_oku_metni_tutmaz(tmp_path):
    p = tmp_path / "etiketli.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [
        {"gun": "2030-03-04", "kova": "REVIEW", "kok": "probot", "dk": 5, "neden": "kisa", "metin": "GIZLI-PROMPT"},
        {"gun": "2030-03-04", "kova": "DERS", "kok": "ders", "dk": 30, "neden": "net", "metin": "GIZLI-PROMPT"},
        {"gun": "2030-03-04", "kova": "OPERASYON", "kok": "probot-ops", "dk": 10, "neden": "kisa-onay"},
    ]) + "\nbozuk satır\n")
    E = hk.etiket_oku(p)
    assert E == {"2030-03-04": {"prompt": 3, "kisa": 2, "probot_dk": 15.0}}
    assert "GIZLI" not in json.dumps(E)


def test_odak_oku_yarim_gun_atlanir_ve_worktrack_tamamlar(tmp_path):
    v = tmp_path / "verim.tsv"
    v.write_text("tarih\tyer\taktif_dk\todak_dk\tnot\n2030-03-04\tOKUL\t300\t200\t\n2030-03-05\tEV\t300\t210\tbugün-yarım\n")
    w = tmp_path / "wt.tsv"
    w.write_text("gun\taktif_dk\todak_dk\tuzun_tek_pencere_dk\n2030-03-05\t320\t220\t0\n2030-03-06\t30\t20\t0\n")
    odak, yer = hk.odak_oku(v, w)
    assert odak == {"2030-03-04": 200.0, "2030-03-05": 220.0} and yer == {"2030-03-04": "OKUL"}


def test_okul_penceresi(tmp_path):
    p = tmp_path / "bloklar.tsv"
    p.write_text("tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin\n"
                 "tespit\t2030-03-04\t13:00\t15:00\t120\t120\tagent\n"       # 60 dk pencerede
                 "tespit\t2030-03-04\t16:00\t18:00\t120\t60\tagent\n")       # 60 dk × 0,5
    assert hk.okul_penceresi(p) == {"2030-03-04": pytest.approx(90.0)}


def test_uyku_oku_guven_ve_gece_yarisi(tmp_path):
    p = tmp_path / "uyku.tsv"
    p.write_text("gece\tuyuma\tuyanma\tsüre_sa\tson_sinyal_türü\tilk_sinyal_türü\tgüven\n"
                 "2030-03-04\t2030-03-05 00:30\t2030-03-05 07:30\t7.0\tx\tx\torta\n"
                 "2030-03-05\t2030-03-05 23:00\t2030-03-06 07:00\t8.0\tx\tx\tdüşük\n")
    U, son = hk.uyku_oku(p)
    assert son == "2030-03-05" and list(U) == ["2030-03-04"] and U["2030-03-04"]["uyuma"] == 24 * 60 + 30


def test_not_tikleri_salt_okunur(tmp_path):
    p = tmp_path / "cfv.sqlite"
    con = sqlite3.connect(p)
    con.executescript("CREATE TABLE source (id INTEGER PRIMARY KEY, snapshot TEXT);"
                      "CREATE TABLE event (id INTEGER PRIMARY KEY, source_id INT, kind TEXT, payload TEXT);"
                      "INSERT INTO source VALUES (1, '2030-03-11');")
    for i, done in enumerate([True, True, False]):
        con.execute("INSERT INTO event (source_id, kind, payload) VALUES (1, 'todo', ?)",
                    (json.dumps({"year": 2030, "week": 10, "done": done}),))
    con.commit()
    con.close()
    tik, snap = hk.not_tikleri(p)
    assert tik == {"2030-W10": 2} and snap == "2030-03-11"


def _git(d, *a, tarih=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@x")
    if tarih:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = tarih
    subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, env=env)


def test_commit_say_depo_gun_ve_worktree_tekil(tmp_path):
    kok = tmp_path / "srv"
    a, b = kok / "probot" / "a", kok / "diger"
    for d in (a, b):
        d.mkdir(parents=True)
        _git(d, "init", "-q")
    for k in range(3):                                   # aynı gün aynı depoda 3 commit → 1 depo-gün
        _git(a, "commit", "-q", "--allow-empty", "-m", f"c{k}", tarih="2030-03-04T10:00:00+03:00")
    _git(b, "commit", "-q", "--allow-empty", "-m", "d", tarih="2030-03-04T11:00:00+03:00")
    _git(b, "commit", "-q", "--allow-empty", "-m", "e", tarih="2030-03-05T11:00:00+03:00")
    _git(a, "worktree", "add", "-q", str(kok / "probot" / "a-wt"))   # aynı depo: ikinci kez sayılmaz
    C = hk.commit_say(kok, dt.date(2030, 3, 4), dt.date(2030, 3, 10), probot_yollari=(str(kok / "probot"),))
    assert C["depo"] == 2
    assert C["gunler"]["2030-03-04"] == {"toplam": 2, "probot": 1, "adet": 4}
    assert C["gunler"]["2030-03-05"] == {"toplam": 1, "probot": 0, "adet": 1}


# ------------------------------------------------------------------------------------------- CLI
@pytest.fixture
def ortam(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    hp = data / "config" / "hedefler.json"
    hp.write_text(json.dumps({"hedefler": HEDEFLER}))
    os.chmod(hp, 0o600)
    monkeypatch.setenv("CFV_DATA", str(data))
    z = tmp_path / "zihin"
    z.mkdir()
    _zihin_tsv(z / "gunluk.tsv", [(g, zrow()) for g in ONCEKI + BU])
    monkeypatch.setenv("CFV_ZIHIN", str(z))
    monkeypatch.setenv("CFV_VERIM", str(tmp_path / "verim-yok"))
    u = tmp_path / "uyku"
    u.mkdir()
    (u / "uyku.tsv").write_text("gece\tuyuma\tuyanma\tsüre_sa\tson_sinyal_türü\tilk_sinyal_türü\tgüven\n" + "".join(
        f"{g}\t{g} 23:50\t{g} 07:00\t{UYKU_IZ}\tx\tx\torta\n" for g in BU))
    monkeypatch.setenv("CFV_UYKU", str(u))
    # beslenme (sentetik): önceki 4 haftanın son 7 günü + bu hafta; protein 111 → md'de "111 g/gün", bp'de yok
    diet = [{"tip": "meta", "synthetic": True}] + [
        {"tip": "gun", "tarih": g, "kcal": 2000, "protein_g": 111, "adim": None, "bakim_kcal": 2300}
        for g in ONCEKI[-7:] + BU]
    (tmp_path / "diet.jsonl").write_text("".join(json.dumps(r) + "\n" for r in diet))
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "diet.jsonl"))
    monkeypatch.setattr(hk, "commit_say", lambda *a, **k: None)
    gonderilen = []
    monkeypatch.setattr(hk, "gonder", lambda t: gonderilen.append(t))
    return data, gonderilen


def test_main_dry_run_yazmaz_gondermez(ortam, capsys):
    data, gonderilen = ortam
    assert hk.main(["--hafta", HAFTA, "--dry-run", "--bugun", BUGUN.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "# Hakem 2030-W10" in out and "GÖNDERİLMEDİ" in out
    assert gonderilen == [] and not (data / "processed" / "hakem").exists()


def test_main_yazar_600_ve_gonderir(ortam, capsys):
    data, gonderilen = ortam
    assert hk.main(["--hafta", HAFTA, "--bugun", BUGUN.isoformat()]) == 0
    p = data / "processed" / "hakem" / f"{HAFTA}.md"
    assert p.is_file() and (p.stat().st_mode & 0o777) == 0o600
    assert (p.parent.stat().st_mode & 0o077) == 0
    assert "GIZLI-TEMA" not in p.read_text()
    assert len(gonderilen) == 1 and gonderilen[0].startswith(f"[hakem] {HAFTA}\n1) ")
    assert "4,4" not in gonderilen[0] and "uyku" not in gonderilen[0].lower()
    assert "4,4" not in capsys.readouterr().out                # journal'a giden özet de sağlıksız
    md = p.read_text()
    sag = md.split("## Sağlık (yalnız bu dosyada)", 1)[1]
    assert "| Protein | 111 g/gün |" in sag and "| Enerji dengesi | −300 kcal/gün |" in sag
    assert "| Adım | — |" in sag                                  # adım yok: sıfır değil
    assert "Kaydı tam gün" in sag and "111" not in md.split("## Sağlık", 1)[0]
    assert "111" not in gonderilen[0] and "kcal" not in gonderilen[0] and "protein" not in gonderilen[0].lower()


def test_beslenme_olcusu_kayit_oncesi_gunleri_saymaz():
    B = {"2030-03-05": {"denge": -100.0, "protein": 90.0, "adim": None, "kayit": "tam"},
         "2030-03-06": {"denge": None, "protein": 110.0, "adim": 4000.0, "kayit": "eksik"}}
    V = {"beslenme": B, "beslenme_ilk": "2030-03-05"}
    gun = [dt.date(2030, 3, 1) + dt.timedelta(days=k) for k in range(7)]       # 1–7 Mart; bugün 7 Mart
    o = hk.olc(V, gun, dt.date(2030, 3, 7))
    assert o["_n"]["beslenme"] == 2                                  # 5 ve 6 Mart (öncesi kayıt yok, bugün bitmedi)
    assert o["denge_ort"] == -100.0 and o["protein_ort"] == 100.0 and o["adim_ort"] == 4000.0
    assert o["kayit_tam_gun"] == 3.5                                 # 1/2 gün tam → haftalık eşdeğer
    assert hk.bicim("adim_ort", 12345.0) == "12.345 adım/gün" and hk.bicim("denge_ort", 150.0) == "+150 kcal/gün"


def test_saglik_olcusu_bayraksiz_hedefte_de_saglik():
    x = hk.hedef_durumu({"ad": "p", "olcu": "protein_ort", "taban": 80, "hedef": 120, "yon": "artir"}, 100.0)
    assert x["saglik"] is True


def test_main_hedefler_yoksa_hata(ortam, capsys):
    data, gonderilen = ortam
    (data / "config" / "hedefler.json").unlink()
    assert hk.main(["--hafta", HAFTA, "--bugun", BUGUN.isoformat()]) == 2
    assert gonderilen == []


def test_hedefler_dogrulama(tmp_path):
    p = tmp_path / "h.json"
    p.write_text(json.dumps({"hedefler": [{"ad": "x", "olcu": "yok", "taban": 0, "hedef": 1, "yon": "artir"}]}))
    with pytest.raises(ValueError):
        hk.hedefleri_oku(p)
    p.write_text(json.dumps({"hedefler": [{"ad": "x", "olcu": "ders_sa", "taban": 0, "yon": "artir"}]}))
    with pytest.raises(ValueError):
        hk.hedefleri_oku(p)


def test_zihin_yarim_gun_atlanir(tmp_path):
    from cfv import hakem
    p = tmp_path / "gunluk.tsv"
    p.write_text("tarih\togrenme_dk\tnot\n2026-01-05\t30\t\n2026-01-06\t5\tbugün-yarım\n", encoding="utf-8")
    z = hakem.zihin_oku(p)
    assert "2026-01-05" in z and "2026-01-06" not in z


# ------------------------------------------------------------------------------------------- öğrenme (cfv.ogrenme)
def _ogr(gunler_, ogrenme=20.0, ogrenme_ders=40.0, laptop=0.0):
    return {g: {"ogrenme_dk": ogrenme, "ogrenme_ders_dk": ogrenme_ders, "laptop_odak_dk": laptop, "yarim": 0.0}
            for g in gunler_}


def test_ogrenme_yeni_olcu_kullanilir():
    V = veri(bu={"ders": 60.0, "ogrenme": 30.0})
    V["ogrenme"] = _ogr(ONCEKI + BU, ogrenme=12.0, ogrenme_ders=50.0, laptop=10.0)
    V["ogrenme_son"] = BU[-1]
    H = hukum(V)
    b = H["bu"]
    assert b["_ogrenme_olcu"] == "tarz"
    assert b["ogrenme_sa"] == pytest.approx(12 * 7 / 60)            # tarz ölçüsü, zihin kovası değil
    assert b["ogrenme_eski_sa"] == pytest.approx(30 * 7 / 60)       # eski ölçü bilgi olarak durur
    assert b["ogrenme_ders_sa"] == pytest.approx(50 * 7 / 60)
    assert b["ogrenme_ders_pay"] == pytest.approx(50 / (278 + 10))  # laptop öğreten odağı paydada
    assert b["ders_ogrenme_45_gun"] == pytest.approx(7.0)
    assert b["ders_sa"] == pytest.approx(7.0)                       # ders zihin DERS kovasından
    assert "konuşma tarzı" in hk.md(H)


def test_ogrenme_bayatsa_eski_olcuye_duser():
    V = veri(bu={"ogrenme": 30.0})
    V["ogrenme"] = _ogr(ONCEKI + BU[:4])
    V["ogrenme_son"] = BU[3]                                        # zihin 7 gün, öğrenme 4 gün: eksikler 0 sayılmaz
    H = hukum(V)
    assert H["bu"].get("_ogrenme_olcu") is None
    assert H["bu"]["ogrenme_sa"] == pytest.approx(30 * 7 / 60)
    assert H["onceki"]["_ogrenme_olcu"] == "tarz"
    assert H["tazelik"]["ogrenme"]["durum"] == "bayat"
    assert "ESKİ" in hk.md(H)


def test_ogrenme_notu_aralik_ve_dogruluk():
    V = veri()
    V["ogrenme"], V["ogrenme_son"] = _ogr(ONCEKI + BU), BU[-1]
    V["ogrenme_ozet"] = {"dogrulama": {"hafta": "2030-W09", "tur_n": 50, "tur_dogruluk": 0.9, "n": 12,
                                       "dogruluk": 0.75},
                         "haftalar": {HAFTA: {"ogrenme_duzeltilmis_sa": 2.0, "ci90_alt_sa": 1.0, "ci90_ust_sa": 3.5}}}
    s = hk.ogrenme_notu(hukum(V))
    assert "%90 (n=50)" in s and "%75 (n=12)" in s and "1,0–3,5 sa/hf" in s
