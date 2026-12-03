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


def test_dagilma_tetikler():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(25, *KOD), (20, *VIDEO)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["dagilma"] == pytest.approx(20 / 45, abs=0.01) and m["dagilma_kat"] == "video"
    assert ou.nedenler(m) == ["dagilma"]
    r = ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(), takvim_fn=bos_takvim)
    assert r["karar"] == "gonder" and r["neden"] == "dagilma" and "%44" in r["metin"] and "video" in r["metin"]


def test_zapping_odak_bloguyla_tetiklemez():
    now = at(15)
    t0 = now.timestamp() - 45 * 60
    # 10 dk'lık hızlı geçiş parçaları, aralarında 2.5 dk boşluk: 25 dk'lık odak bloğu oluşamaz
    zap = []
    for k in range(4):
        zap += seq(t0 + k * 12.5 * 60, [(0.25, *KOD), (0.25, *TERM)] * 20)
    m = ou.olc(zap, now.timestamp(), CAT, None)
    assert m["gecis_saat"] > ou.GECIS_ESIK and not m["odak_blogu"]
    assert ou.nedenler(m) == ["zapping"]
    # aynı geçiş hızı ama pencere bir odak bloğuyla kesişiyor → zapping yok
    blok = seq(t0 - 30 * 60, [(30, *KOD)]) + seq(t0, [(0.3, *KOD), (0.3, *TERM)] * 75)
    m2 = ou.olc(blok, now.timestamp(), CAT, None)
    assert m2["odak_blogu"] and "zapping" not in ou.nedenler(m2)


def test_az_veri_ve_uzun_tek_pencere_sayilmaz():
    now = at(9)
    # gece açık kalmış 10 sa'lik video + sabah 5 dk kod: değerlendirme için aktif süre yetmez
    rows = [row(now.timestamp() - 10 * 3600 - 300, 10 * 3600, *VIDEO)] + seq(now.timestamp() - 300, [(5, *KOD)])
    m = ou.olc(rows, now.timestamp(), CAT, None)
    assert m["dagilma"] == 0 and ou.nedenler(m) == []


@pytest.mark.parametrize("now,sebep", [(at(23, 45), "sessiz-saat"), (at(6, 10), "sessiz-saat"), (at(3), "sessiz-saat")])
def test_sessiz_saat(now, sebep):
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    assert ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(), takvim_fn=bos_takvim)["sebep"] == sebep


def test_bosta_ve_veri_eski():
    now = at(15)
    rows = seq(now.timestamp() - 80 * 60, [(45, *VIDEO)])   # son aktif satır 35 dk önce bitti
    assert ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(), takvim_fn=bos_takvim)["sebep"] == "bosta"
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    eski = now.timestamp() - 40 * 60
    assert ou.karar(rows, now, {}, CAT, None, mtime=eski, takvim_fn=bos_takvim)["sebep"] == "veri-eski"


def test_toplanti_penceresi_sessiz():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(40, *VIDEO), (5, "zoom", "ornek toplanti")])
    assert ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(), takvim_fn=bos_takvim)["sebep"] == "toplantida"


def test_sinirlar():
    now = at(15)
    st = {"gonderilen": [{"zaman": (now - dt.timedelta(minutes=40)).isoformat(), "neden": "dagilma", "varyant": 0}]}
    assert ou.sinir(st, now) == "saatte-1"
    st = {"gonderilen": [{"zaman": at(h).isoformat(), "neden": "dagilma", "varyant": 0} for h in (8, 9, 10, 11, 12)]}
    assert ou.sinir(st, now) == "gunde-5"
    assert ou.sinir(st, at(15, d=3)) is None                 # ertesi gün sıfırlanır
    st = {"gonderilen": [{"zaman": at(13, 50).isoformat(), "neden": "dagilma", "varyant": 0}]}
    assert ou.sinir(st, now) is None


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


def test_takvim_karari_ve_hata():
    now = at(15)
    rows = seq(now.timestamp() - 45 * 60, [(45, *VIDEO)])
    r = ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(),
                 takvim_fn=lambda n: [ev(at(14), at(16), "Çerçi görüşme")])
    assert r["sebep"] == "takvimde-insan"

    def bozuk(n):
        raise RuntimeError("gog rc=1")
    r = ou.karar(rows, now, {}, CAT, None, mtime=now.timestamp(), takvim_fn=bozuk)
    assert r["karar"] == "gonder" and "takvim_hata" in r


def test_metin_tekrar_etmez():
    m = {"dagilma": 0.5, "dagilma_kat": "sosyal", "gecis_saat": 170, "kok": 6}
    st = {"gonderilen": []}
    seen = []
    for _ in range(len(ou.METIN["dagilma"])):
        txt, i = ou.metin("dagilma", m, st)
        st["gonderilen"].append({"zaman": "x", "neden": "dagilma", "varyant": i})
        seen.append(txt)
    assert len(set(seen)) == len(seen) == 6 and all("sosyal medya" in t and "%50" in t for t in seen)
    for n in ou.METIN:
        assert len(ou.METIN[n]) >= 5
        for k in range(len(ou.METIN[n])):
            assert "{" not in ou.METIN[n][k].format(pay=1, kat="video", gecis=1, kok=1)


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
    rows = seq(now.timestamp() - 30 * 60, [(30 / 7, "kitty", f"rush {a}") for a in adlar])
    m = ou.olc(rows, now.timestamp(), CAT, hy)
    assert m["kok"] == 6 and "agent" in ou.nedenler(m)
    m = ou.olc(rows[1:], now.timestamp(), CAT, hy)
    assert m["kok"] == 5 and "agent" not in ou.nedenler(m)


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
    import os
    os.utime(ou.SRC / "activity.jsonl", (now.timestamp(), now.timestamp()))
    ou.main([])
    assert len(sent) == 1
    st = json.loads(ou.state_path().read_text())
    assert st["gonderilen"][0]["neden"] == "dagilma" and st["son_tur"]["karar"] == "gonder"
    assert "title" not in json.dumps(st) and "YouTube" not in json.dumps(st)
    ou.main([])                                             # 5 dk sonra tekrar: saatte 1 sınırı
    assert len(sent) == 1 and json.loads(ou.state_path().read_text())["son_tur"]["sebep"] == "saatte-1"
