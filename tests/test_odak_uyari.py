"""odak_uyari: ölçüm, kurallar, sessizlik/sınırlar, takvim, metin döngüsü, kök eşlemesi, --dry-run.

Tüm veri uydurma; laptop-notify / bp / gog hiçbir testte gerçekten çağrılmaz.
"""

import datetime as dt
import json

import pytest

from cfv import odak_uyari as ou
from cfv import worktrack_analiz as wa

TR = dt.timezone(dt.timedelta(hours=3))
CAT = wa.Kategorici([])


def at(h, m=0, d=2):
    return dt.datetime(2026, 11, d, h, m, tzinfo=TR)


def row(start, dur, cls="kitty", title="ornek kabuk"):
    return {"start": start, "end": start + dur, "dur": dur, "class": cls, "title": title, "ws": "1", "work": False}


def seq(t0, items):
    """[(dk, cls, title)] → ardışık satırlar."""
    out, t = [], t0
    for dk, cls, title in items:
        out.append(row(t, dk * 60, cls, title))
        t += dk * 60
    return out


VIDEO = ("firefox", "ornek dizi - YouTube")
KOD = ("code", "ornek.py - proje")
TERM = ("kitty", "ornek kabuk")


def bos_takvim(now):
    return []


def k(rows, now, st=None, **kw):
    kw.setdefault("geldi", now.timestamp())
    kw.setdefault("takvim_fn", bos_takvim)
    return ou.karar(rows, now, st or {}, CAT, None, **kw)


def test_a_video_sonra_is_uyarmaz():
    """Bugünkü hata: 20 dk video, sonra 10 dk iş → uyarı YOK (eski 45 dk kuralı %44 video diye uyarıyordu)."""
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(15, *KOD), (20, *VIDEO), (6, *KOD), (4, *TERM)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["seri_dk"] == 0 and ou.nedenler(m) == []
    assert k(rows, now)["sebep"] == "normal"
    # yalnız 3 dk iş bile yeter: seri bitmiştir
    rows = seq(now.timestamp() - 23 * 60, [(20, *VIDEO), (3, *KOD)])
    assert k(rows, now)["karar"] == "yok"
    # 1.5 dk iş: seri sürüyor sayılır ama son 3 dk'nın yarısı video değil → yine yok
    rows = seq(now.timestamp() - 21.5 * 60, [(20, *VIDEO), (1.5, *KOD)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["seri_dk"] >= 20 and m["son_dag"] == 0.5 and k(rows, now)["karar"] == "gonder"
    rows = seq(now.timestamp() - 22 * 60, [(20, *VIDEO), (2, *KOD)])
    assert k(rows, now)["karar"] == "yok"


def test_b_suren_video_uyarir():
    now = at(15)
    rows = seq(now.timestamp() - 44 * 60, [(30, *KOD), (14, *VIDEO)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["seri_dk"] == 14 and m["seri_kat"] == "video" and m["seri_bas"] == round(now.timestamp() - 14 * 60)
    r = k(rows, now)
    assert r["karar"] == "gonder" and r["neden"] == "dagilma" and r["seviye"] == 1
    assert r["metin"] == "Tuna, iş var, napıyon? 14 dk'dır video."
    assert "YouTube" not in json.dumps(r) and "dizi" not in r["metin"]
    # 10 dk'lık seri: henüz eşik altı
    rows = seq(now.timestamp() - 40 * 60, [(30, *KOD), (10, *VIDEO)])
    assert k(rows, now)["sebep"] == "normal"
    # canlı tmux girdisi (agent terminalinde yazıyor) → işe dönmüş, uyarı yok
    rows = seq(now.timestamp() - 44 * 60, [(30, *KOD), (14, *VIDEO)])
    assert k(rows, now, girdi=now.timestamp() - 60)["sebep"] == "tmux-girdi"
    assert k(rows, now, girdi=now.timestamp() - 10 * 60)["karar"] == "gonder"
    # dosyanın son satırı video ve 3 dk önce bitti (odak değişti, sonrası henüz gelmedi); o andan beri tmux girdisi var
    rows = seq(now.timestamp() - 47 * 60, [(30, *KOD), (14, *VIDEO)])
    assert k(rows, now, girdi=now.timestamp() - 2.5 * 60)["sebep"] == "tmux-girdi"
    assert k(rows, now, girdi=now.timestamp() - 5 * 60)["karar"] == "gonder"            # girdi videodan önce


def test_c_seri_surerse_ikinci_sert_uyari():
    base = at(15).timestamp() - 40 * 60          # 14:20 video başlıyor, sürüyor
    rows = seq(base - 20 * 60, [(20, *KOD)]) + seq(base, [(3, *VIDEO)] * 30)
    st = {"gonderilen": []}

    def tur(h, m):
        now = at(h, m)
        r = k([x for x in rows if x["start"] < now.timestamp()], now, st)
        if r["karar"] == "gonder":
            st["gonderilen"].append({x: r[x] for x in ("zaman", "neden", "tur", "seviye", "varyant", "seri_bas")})
        return r
    gid = [(m, r) for m in range(30, 60, 2) for r in [tur(14, m)] if r["karar"] == "gonder"]
    gid += [(60 + m, r) for m in range(0, 50, 2) for r in [tur(15, m)] if r["karar"] == "gonder"]
    dk = [m for m, _ in gid]
    assert dk[0] == 32 and gid[0][1]["seviye"] == 1                     # seri 12 dk
    assert dk[1] == 50 and gid[1][1]["seviye"] == 2                     # seri 30 dk (ilkinden 18 dk sonra): sert
    assert gid[1][1]["tur"] == "dagilma_sert" and "30 dk" in gid[1][1]["metin"]
    assert gid[1][1]["metin"] in [t.format(dk=30, kat="video") for t in ou.METIN["dagilma_sert"]]
    assert len(dk) == 2                                                  # sonrası en çok saatte 1 (15:50'ye kadar yok)
    r = tur(15, 50)
    assert r["karar"] == "gonder" and r["seviye"] == 2 and "90 dk" in r["metin"]


def test_d_kisa_is_arasi_seriyi_bozmaz():
    now = at(15)
    rows = seq(now.timestamp() - 50 * 60, [(30, *KOD), (8, *VIDEO), (2, *KOD), (10, *VIDEO)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["seri_dk"] == 20 and m["seri_pay"] == 0.9
    r = k(rows, now)
    assert r["karar"] == "gonder" and "20 dk" in r["metin"]
    # 3 dk iş arası seriyi böler: yalnız son 10 dk sayılır → eşik altı
    rows = seq(now.timestamp() - 51 * 60, [(30, *KOD), (8, *VIDEO), (3, *KOD), (10, *VIDEO)])
    assert ou.olc(rows, now.timestamp(), CAT, None)["seri_dk"] == 10 and k(rows, now)["sebep"] == "normal"
    # nötr (iletişim) 5 dk bozmaz, 8 dk boşta bozar
    rows = seq(now.timestamp() - 50 * 60, [(27, *KOD), (8, *VIDEO), (5, "telegram", "x"), (10, *VIDEO)])
    assert ou.olc(rows, now.timestamp(), CAT, None)["seri_dk"] == 23
    rows = (seq(now.timestamp() - 60 * 60, [(30, *KOD), (8, *VIDEO)])
            + seq(now.timestamp() - 10 * 60, [(10, *VIDEO)]))                # arada 12 dk veri yok
    assert ou.olc(rows, now.timestamp(), CAT, None)["seri_dk"] == 10


@pytest.mark.parametrize("now,sebep", [(at(23, 45), "sessiz-saat"), (at(6, 10), "sessiz-saat"), (at(3), "sessiz-saat")])
def test_e_sessiz_saat(now, sebep):
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    assert k(rows, now)["sebep"] == sebep
    gunduz = now.replace(hour=12)
    assert k(seq(gunduz.timestamp() - 45 * 60, [(45, *VIDEO)]), gunduz)["karar"] == "gonder"


def test_bilinmeyen_ve_veri_eski():
    now = at(15)
    rows = seq(now.timestamp() - 60 * 60, [(45, *VIDEO)])   # son bilinen an 15 dk önce: şu an bilinmiyor
    assert k(rows, now)["sebep"] == "bilinmiyor"
    rows = seq(now.timestamp() - 53 * 60, [(45, *VIDEO)])   # 8 dk önce: hâlâ değerlendirilir
    assert k(rows, now)["karar"] == "gonder"
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    assert k(rows, now, geldi=now.timestamp() - 40 * 60)["sebep"] == "veri-eski"


def test_acik_pencere_current_json(tmp_path):
    now = at(15).timestamp()
    rows = seq(now - 30 * 60, [(16, *KOD), (2, *VIDEO)])         # dosyada yalnız 2 dk video; sonra açık pencere
    p = tmp_path / "current.json"
    assert ou.acik_pencere(rows, p) is rows                       # dosya yok
    p.write_text(json.dumps({"start": now - 12 * 60, "seen": now - 20, "class": VIDEO[0], "title": VIDEO[1]}))
    r2 = ou.acik_pencere(rows, p)
    assert len(r2) == 3 and ou.olc(r2, now - 20, CAT, None)["seri_dk"] > 13
    p.write_text(json.dumps({"start": now - 40 * 60, "seen": now - 35 * 60, "class": "x"}))   # eski
    assert ou.acik_pencere(rows, p) is rows


def test_toplanti_penceresi_sessiz():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(40, *VIDEO), (5, "zoom", "ornek toplanti")])
    assert k(rows, now)["sebep"] == "toplantida"


def test_zapping_suren_ve_biten():
    now = at(15)
    t0 = now.timestamp() - 20 * 60
    zap = seq(t0 - 30 * 60, [(25, *KOD)]) + seq(t0, [(0.25, *KOD), (0.25, *TERM)] * 40)   # 20 dk zıplama
    m = ou.olc(zap, now.timestamp(), CAT, None)
    assert m["gecis_saat"] > ou.GECIS_ESIK and m["son_gecis_saat"] > ou.GECIS_ESIK and not m["odak_blogu"]
    assert ou.nedenler(m) == ["zapping"] and m["zap_dk"] == 20
    r = k(zap, now)
    assert r["neden"] == "zapping" and "20 dk" in r["metin"]
    # son 5 dk tek pencereye oturmuş: geçmiş zapping uyarı sebebi değil
    zap2 = seq(t0 - 25 * 60, [(20, *KOD)]) + seq(t0 - 5 * 60, [(0.25, *KOD), (0.25, *TERM)] * 40) \
        + seq(now.timestamp() - 5 * 60, [(5, *KOD)])
    assert "zapping" not in ou.nedenler(ou.olc(zap2, now.timestamp(), CAT, None))


def test_sinirlar():
    now = at(15)
    d = lambda z, **x: {"zaman": z.isoformat(), "neden": "dagilma", "varyant": 0, **x}
    st = {"gonderilen": [d(now - dt.timedelta(minutes=10))]}
    assert ou.sinir(st, now) == ("yeni-aralik", 1)
    assert ou.sinir(st, now + dt.timedelta(minutes=11)) == (None, 1)        # farklı seri: 20 dk sonra serbest
    st = {"gonderilen": [d(at(h)) for h in (8, 9, 10, 11, 12)]}
    assert ou.sinir(st, now)[0] == "gunde-5"
    assert ou.sinir(st, at(15, d=3))[0] is None                              # ertesi gün sıfırlanır
    sb = at(14, 30).timestamp()
    st = {"gonderilen": [d(at(14, 45), seri_bas=sb)]}
    assert ou.sinir(st, at(14, 55), seri_bas=sb, seri_sn=1800) == ("tekrar-bekle", 2)   # 15 dk dolmadı
    assert ou.sinir(st, at(15), seri_bas=sb, seri_sn=1700) == ("tekrar-bekle", 2)      # seri < 30 dk
    assert ou.sinir(st, at(15), seri_bas=sb, seri_sn=1800) == (None, 2)
    st["gonderilen"].append(d(at(15), seri_bas=sb))
    assert ou.sinir(st, at(15, 50), seri_bas=sb)[0] == "tekrar-bekle"     # üçüncü: saatte 1
    assert ou.sinir(st, at(16), seri_bas=sb) == (None, 2)
    st = {"gonderilen": [d(at(14), neden="zapping")]}
    assert ou.sinir(st, at(14, 30), "zapping")[0] == "saatte-1"
    assert ou.sinir(st, at(14, 30), "agent")[0] is None


def ev(s, e, summary="", **kw):
    return {"summary": summary, "start": {"dateTime": s.isoformat()}, "end": {"dateTime": e.isoformat()}, **kw}


def test_takvim_insan_etkinligi():
    now = at(15)
    a, b = at(14, 30), at(15, 30)
    assert ou.insan_etkinligi([ev(a, b, "Çerçi ile sync")], now)
    assert ou.insan_etkinligi([ev(a, b, "proje toplantısı")], now)
    assert ou.insan_etkinligi([ev(a, b, "x", attendees=[{"self": True}, {"email": "a@example.com"}])], now)
    assert ou.insan_etkinligi([ev(a, b, "x", hangoutLink="https://meet.example/abc")], now)
    assert not ou.insan_etkinligi([ev(a, b, "kod yaz")], now)                       # yalnız kendine blok
    assert not ou.insan_etkinligi([ev(at(16), at(17), "toplantı")], now)           # şu an değil
    assert not ou.insan_etkinligi([{"summary": "toplantı", "start": {"date": "2026-11-02"},
                                    "end": {"date": "2026-11-03"}}], now)        # tüm gün
    assert not ou.insan_etkinligi([ev(a, b, "toplantı", status="cancelled")], now)


def test_takvim_mola_ve_tatil():
    now = at(13)
    assert ou.planli_bosluk([ev(at(12, 30), at(13, 30), "öğle yemeği")], now)
    assert ou.planli_bosluk([ev(at(12, 30), at(13, 30), "Mola")], now)
    assert ou.planli_bosluk([{"summary": "Tatil", "start": {"date": "2026-11-02"}, "end": {"date": "2026-11-03"}}], now)
    assert not ou.planli_bosluk([{"summary": "Doğum günü", "start": {"date": "2026-11-02"},
                                  "end": {"date": "2026-11-03"}}], now)
    assert not ou.planli_bosluk([ev(at(12, 30), at(13, 30), "kod yaz")], now)
    assert not ou.planli_bosluk([ev(at(14), at(15), "yemek")], now)


def test_takvim_karari_ve_hata():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    assert k(rows, now, takvim_fn=lambda n: [ev(at(14), at(16), "Çerçi görüşme")])["sebep"] == "takvimde-insan"
    assert k(rows, now, takvim_fn=lambda n: [ev(at(14), at(16), "akşam yemeği")])["sebep"] == "takvimde-mola"

    def bozuk(n):
        raise RuntimeError("gog rc=1")
    r = k(rows, now, takvim_fn=bozuk)
    assert r["karar"] == "gonder" and "takvim_hata" in r


def test_metin_tekrar_etmez_ve_baslik_yok():
    m = {"seri_dk": 18.4, "seri_kat": "sosyal", "zap_dk": 10, "kok": 6}
    for tur in ou.METIN:
        st = {"gonderilen": []}
        seen = []
        for _ in range(len(ou.METIN[tur])):
            txt, i = ou.metin(tur, m, st)
            st["gonderilen"].append({"zaman": "x", "neden": tur, "tur": tur, "varyant": i})
            seen.append(txt)
        assert len(set(seen)) == len(seen) >= 5
        assert all("{" not in t and len(t) <= 90 for t in seen)
        if tur.startswith("dagilma"):
            assert all("18 dk" in t and "sosyal medya" in t for t in seen)
    assert ou.metin("dagilma", m, {})[0] == "Tuna, iş var, napıyon? 18 dk'dır sosyal medya."


def test_hiyerarsi_kok_ve_agent_kurali():
    hy = ou.Hiyerarsi({"server-main": None, "blueprint": "server-main", "proje-a": "server-main",
                       "proje-a-alt": "proje-a", "proje-a-alt-x": "proje-a-alt", "proje-b": "server-main",
                       "proje-c": "server-main", "lab-d": "server-main", "lab-e": "server-main",
                       "lab-f": "server-main"})
    assert hy.kok("rush", "proje-a-alt-x") == "proje-a"
    assert hy.kok("rush", "server-main") == "UST" and hy.kok("rush", "blueprint") == "UST"
    assert hy.kok("rush", "proje-a-alt-xx") == "proje-a"                  # yakın ad
    assert hy.kok("lush", "deneme2") == "lush:deneme"
    now = at(15)
    adlar = ["proje-a-alt", "proje-b", "proje-c", "lab-d", "lab-e", "lab-f", "server-main"]
    rows = seq(now.timestamp() - 15 * 60, [(15 / 7, "kitty", f"rush {a}") for a in adlar])
    m = ou.olc(rows, now.timestamp(), CAT, hy)
    assert m["kok"] == 6 and m["son_kok"] >= 2 and "agent" in ou.nedenler(m)
    m = ou.olc(rows[1:], now.timestamp(), CAT, hy)
    assert m["kok"] == 5 and "agent" not in ou.nedenler(m)
    # 6 kök geçmişte kaldı, son 5 dk tek agent: uyarı yok
    rows2 = (seq(now.timestamp() - 15 * 60, [(10 / 7, "kitty", f"rush {a}") for a in adlar])
             + seq(now.timestamp() - 5 * 60, [(5, "kitty", "rush proje-b")]))
    m = ou.olc(rows2, now.timestamp(), CAT, hy)
    assert m["kok"] == 6 and m["son_kok"] == 1 and "agent" not in ou.nedenler(m)


def test_read_tail_yarim_satir(tmp_path):
    p = tmp_path / "activity.jsonl"
    lines = [json.dumps(row(1000.0 + i * 10, 10)) for i in range(50)]
    p.write_text("\n".join(lines) + "\n" + '{"start": 2000, "en')         # yazılırken kopyalanmış son satır
    assert len(ou.read_tail(p)) == 50
    assert 0 < len(ou.read_tail(p, nbytes=500)) < 50


def _kur(tmp_path, monkeypatch, rows):
    src = tmp_path / "src"
    src.mkdir()
    (src / "activity.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(ou, "SRC", src)
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(ou.Hiyerarsi, "from_bp", classmethod(lambda cls, cache=None: cls({})))
    calls = []

    def fake_run(cmd, **kw):        # laptop-notify / bp / gog: hiçbiri gerçekten çalışmaz
        calls.append(cmd[0])
        raise OSError("testte dış komut yok")
    monkeypatch.setattr(ou.subprocess, "run", fake_run)
    return calls


def test_main_dry_run_yan_etkisiz(tmp_path, monkeypatch, capsys):
    now = at(15)
    calls = _kur(tmp_path, monkeypatch, seq(now.timestamp() - 45 * 60, [(45, *VIDEO)]))
    assert ou.main(["--dry-run", "--simdi", "2026-11-02T15:00"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["karar"] == "gonder" and "takvim_hata" in r
    assert "laptop-notify" not in calls and "bp" not in calls
    assert not ou.state_path().exists()


def test_main_gonderir_ve_durumu_yazar(tmp_path, monkeypatch, capsys):
    now = dt.datetime.now(TR).replace(hour=15, minute=0, second=0, microsecond=0)
    _kur(tmp_path, monkeypatch, seq(now.timestamp() - 45 * 60, [(45, *VIDEO)]))
    sent = []
    monkeypatch.setattr(ou, "gonder", lambda txt: sent.append(txt) or [])

    class Saat(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(ou.dt, "datetime", Saat)
    monkeypatch.setattr(ou, "gelis_ani", lambda p: now.timestamp())
    ou.main([])
    assert len(sent) == 1
    st = json.loads(ou.state_path().read_text())
    g = st["gonderilen"][0]
    assert g["neden"] == "dagilma" and g["seviye"] == 1 and g["seri_bas"] and st["son_tur"]["karar"] == "gonder"
    assert "title" not in json.dumps(st) and "YouTube" not in json.dumps(st) and "dizi" not in json.dumps(st)
    ou.main([])                                             # hemen tekrar: aynı seri, 15 dk dolmadı
    assert len(sent) == 1 and json.loads(ou.state_path().read_text())["son_tur"]["sebep"] == "tekrar-bekle"


def test_main_gelis_ani_current_json(tmp_path, monkeypatch, capsys):
    """activity.jsonl uzun süredir değişmedi (tek pencere), current.json yeni geldi → veri eski sayılmaz."""
    now = dt.datetime.now(TR).replace(hour=15, minute=0, second=0, microsecond=0)
    _kur(tmp_path, monkeypatch, seq(now.timestamp() - 45 * 60, [(45, *VIDEO)]))

    class Saat(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(ou.dt, "datetime", Saat)
    eski = now.timestamp() - 40 * 60
    monkeypatch.setattr(ou, "gelis_ani", lambda p: now.timestamp() if p.name == "current.json" else eski)
    assert ou.main(["--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["sebep"] == "veri-eski"        # current.json yok
    (ou.SRC / "current.json").write_text("{}")
    assert ou.main(["--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out).get("sebep") != "veri-eski"


# ---- ders videosu (Tuna, 10 Ara 2026: "ders videosu izliyorum, ders çalışıyorum") --------------------------

DERS = ("firefox", "CE243 Lecture 7 - Finite State Machines - YouTube")
DERS_MPV = ("mpv", "ENGG110 ders 4.mp4")
BELIRSIZ = ("firefox", "YouTube")


def test_ders_videosu_dagitici_degil():
    """Eğitim işaretli video kategorisi video-ders; DAGITICI değil, odak_uyari için İŞ."""
    assert CAT(*DERS) == "video-ders" and CAT(*DERS_MPV) == "video-ders"
    assert CAT(*VIDEO) == "video"
    assert "video-ders" not in wa.DAGITICI and "video-ders" in ou.IS


def test_ders_videosu_uyari_vermez():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(45, *DERS)])
    assert "dagilma" not in ou.nedenler(k(rows, now)["olcum"])


def test_ayni_sure_eglence_videosu_uyari_verir():
    """Aynı süre, aynı uygulama — yalnız başlık farklı: eğlence videosu hâlâ uyarır."""
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    assert "dagilma" in ou.nedenler(k(rows, now)["olcum"])


def test_ders_videosu_seriyi_bozar():
    """Dağıtıcı → ders videosu → dağıtıcı: ders arası seriyi keser, seri yalnız son parçadır."""
    now = at(15)
    rows = seq(now.timestamp() - 60 * 60, [(20, *VIDEO), (25, *DERS), (15, *VIDEO)])
    m = k(rows, now)["olcum"]
    assert m["seri_dk"] <= 16


def test_baslik_belirsizse_esik_uzar():
    """Başlık yalnız platform adıysa içerik bilinmiyor: 20 dk'da uyarmaz, 30 dk'da uyarır."""
    assert ou.baslik_belirsiz("YouTube") and ou.baslik_belirsiz("Netflix - Google Chrome")
    assert not ou.baslik_belirsiz("ornek dizi - YouTube")
    now = at(15)
    m20 = k(seq(now.timestamp() - 20 * 60, [(20, *BELIRSIZ)]), now)["olcum"]
    assert m20["belirsiz_pay"] >= ou.BELIRSIZ_PAY and "dagilma" not in ou.nedenler(m20)
    m30 = k(seq(now.timestamp() - 30 * 60, [(30, *BELIRSIZ)]), now)["olcum"]
    assert "dagilma" in ou.nedenler(m30)


def test_ders_basligi_durumda_yazmaz():
    """Başlık metni hiçbir çıktıya sızmaz (repo public)."""
    now = at(15)
    r = k(seq(now.timestamp() - 45 * 60, [(45, *DERS)]), now)
    assert "CE243" not in json.dumps(r, ensure_ascii=False)


def test_kanal_adi_olmadan_akademik_baslik():
    """YouTube başlığında kanal adı geçmez; konu sözcüğü tek işaret olabilir (10 Ara 2026 vakası)."""
    assert CAT("google-chrome", "(160) Vectors | Chapter 1, Essence of linear algebra - YouTube") == "video-ders"
    assert CAT("google-chrome", "Top 100 Hits 2026 - YouTube") == "video"
    assert CAT("google-chrome", "ornek dizi 3. bolum fragman - YouTube") == "video"


def test_takvimde_ders_blogu_uyariyi_keser():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    ev = [{"summary": "CE243 ders çalışma", "start": {"dateTime": at(14).isoformat()},
           "end": {"dateTime": at(17).isoformat()}}]
    assert ou.ders_etkinligi(ev, now)
    r = k(rows, now, takvim_fn=lambda n: ev)
    assert r["karar"] == "yok" and r["sebep"] == "takvimde-ders"
    bos = k(rows, now, takvim_fn=bos_takvim)
    assert bos["karar"] == "gonder"


# ---- ders-main öğrenme listesi (Tuna, 10 Ara 2026: "öğrenmek istediğim yönde bir videoysa problem olmamalı")

def test_ogrenme_listesi_video_ders_yapar(tmp_path, monkeypatch):
    """Liste repo dışında, yereldedir; şeması esnektir; yoksa kurallar aynen devam eder."""
    (tmp_path / "ogrenme.json").write_text(json.dumps(
        {"ogrendi": ["lineer cebir"], "ogrenmek_istiyor": [{"ad": "kontrol teorisi"}, {"konu": "FPGA"}]},
        ensure_ascii=False))
    assert wa.ogrenme_konulari(tmp_path) == ["lineer cebir", "kontrol teorisi", "fpga"]
    c = wa.Kategorici(wa.load_extra(tmp_path))
    assert c("google-chrome", "kontrol teorisi giris - YouTube") == "video-ders"
    assert c("mpv", "FPGA ile tasarim.mp4") == "video-ders"
    assert c("google-chrome", "ornek eglence videosu - YouTube") == "video"
    assert c("google-chrome", "github.com - kontrol teorisi repo") == "gelistirme"   # video sitesi değil


def test_ogrenme_listesi_yoksa_sessizce_devam(tmp_path):
    assert wa.ogrenme_konulari(tmp_path) == [] and wa.ogrenme_kurallari(tmp_path) == []
    (tmp_path / "ogrenme.json").write_text("bozuk json {{")
    assert wa.ogrenme_konulari(tmp_path) == []
    (tmp_path / "ogrenme.json").write_text(json.dumps(["ab", "  ", "kuantum optik"]))
    assert wa.ogrenme_konulari(tmp_path) == ["kuantum optik"]                        # 1-2 harfli atılır


def test_ogrenme_ders_main_semasi(tmp_path):
    """ders-main'in düzeni: courses[]{code,name,en[],tr[]} + fields[] + channels[] + generic[].

    Konu olmayan alanlar (updated/status/until) konu listesine girmemeli."""
    (tmp_path / "ogrenme.json").write_text(json.dumps({
        "_about": "ornek", "updated": "2026-12-14",
        "courses": [{"code": "ABC101", "name": "Ornek Ders", "status": "active", "until": "2026-12-14",
                     "en": ["sample topic"], "tr": ["ornek konu"]}],
        "fields": [{"name": "Ornek alan", "en": ["sample field"], "tr": []}],
        "channels": ["Ornek Kanal"], "generic": ["lecture"]}, ensure_ascii=False))
    k = wa.ogrenme_konulari(tmp_path)
    assert "abc101" in k and "sample topic" in k and "ornek konu" in k and "ornek kanal" in k
    assert "2026-12-14" not in k and "active" not in k and "ornek" not in k      # _about/status/until yok
    c = wa.Kategorici(wa.load_extra(tmp_path))
    assert c("google-chrome", "sample topic explained - YouTube") == "video-ders"
    assert c("google-chrome", "2026-12-14 vlog - YouTube") == "video"


def test_ogrenme_elenmis_konular_listesi_onceliklidir(tmp_path):
    """Üstte düz "konular" varsa yalnız o kullanılır (+ ders kodları): courses[].en içindeki
    çok anlamlı kelimeler ("matrix" → "The Matrix" filmi) geri sızmasın."""
    (tmp_path / "ogrenme.json").write_text(json.dumps({
        "konular": ["eigenvector", "gram-schmidt"],
        "courses": [{"code": "ABC101", "en": ["matrix", "final", "limit"]}],
        "generic": ["series"]}, ensure_ascii=False))
    k = wa.ogrenme_konulari(tmp_path)
    assert k == ["eigenvector", "gram-schmidt", "abc101"]
    c = wa.Kategorici(wa.load_extra(tmp_path))
    assert c("google-chrome", "eigenvector nedir - YouTube") == "video-ders"
    assert c("google-chrome", "ABC101 vize cozumu - YouTube") == "video-ders"
    assert c("google-chrome", "The Matrix - final sahne - YouTube") == "video"


def test_ogrenme_cok_kelimeli_ifadeler_konular_disindan_da_alinir(tmp_path):
    """Liste sahibi uzun ifadeyi courses[].en'e yazarsa da yakalanır; tek kelimeler alınmaz."""
    (tmp_path / "ogrenme.json").write_text(json.dumps({
        "konular": ["eigenvector"],
        "courses": [{"code": "ABC101", "en": ["static equilibrium", "matrix", "final"]}]}, ensure_ascii=False))
    k = wa.ogrenme_konulari(tmp_path)
    assert "static equilibrium" in k and "abc101" in k
    assert "matrix" not in k and "final" not in k
    c = wa.Kategorici(wa.load_extra(tmp_path))
    assert c("google-chrome", "static equilibrium problem - YouTube") == "video-ders"
    assert c("google-chrome", "sezon finali - YouTube") == "video"
