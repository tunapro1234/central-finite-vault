"""worktrack: ham kopya (cfv.worktrack_cek), ingest (sources/worktrack), analiz (cfv.worktrack_analiz), tazelik.

Tüm veri uydurma: uygulama sınıfları ve pencere başlıkları gerçek kullanımdan alınmadı.
"""

import datetime as dt
import gzip
import json
import os
import sqlite3

import pytest

from cfv import db
from cfv import worktrack_analiz as an
from cfv import worktrack_cek as wc
from cfv.sources import worktrack as wt

TR = dt.timezone(dt.timedelta(hours=3))
HOST = "ornekhost"


def T(d, h, m=0, s=0):
    return dt.datetime(2026, 11, d, h, m, s, tzinfo=TR).timestamp()


def row(start, dur, cls="kitty", title="ornek kabuk", work=False, block=None, ws="1"):
    return {"start": round(start, 3), "end": round(start + dur, 3), "dur": dur, "class": cls, "title": title,
            "ws": ws, "work": work, "block": block}


def jl(rows):
    return "".join(json.dumps(r) + "\n" for r in rows)


def write_src(src, rows, events=(), *, tail="", raw_text=None):
    d = src / HOST
    d.mkdir(parents=True, exist_ok=True)
    (d / "activity.jsonl").write_text(raw_text if raw_text is not None else jl(rows) + tail)
    (d / "events.jsonl").write_text(jl(events))
    (d / "export.json").write_text(json.dumps({"host": HOST, "days": []}))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    src = tmp_path / "kaynak"
    src.mkdir()
    monkeypatch.setattr(wc, "SRC_ROOT", src)
    return src, tmp_path / "data" / "raw" / "worktrack"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(db.init_db(tmp_path / "t.sqlite"))
    c.row_factory = sqlite3.Row
    yield c
    c.close()


def ingest(conn):
    with conn:
        return wt.ingest(conn)


def events(conn, kind):
    return conn.execute("SELECT * FROM event WHERE kind=? ORDER BY start_utc", (kind,)).fetchall()


D1, D2, D3 = dt.date(2026, 11, 10), dt.date(2026, 11, 11), dt.date(2026, 11, 12)
BASE = [row(T(10, 9, 0), 60), row(T(10, 9, 1), 30, "google-chrome", "Ornek Sayfa - Google Chrome"),
        row(T(10, 9, 2), 120)]


# ---- ham kopya ----------------------------------------------------------------------------------------------

def test_ilk_tam_sonra_delta_yarim_satir_beklenir(env):
    src, root = env
    partial = json.dumps(row(T(10, 9, 5), 10))
    write_src(src, BASE, tail=partial[:20])                       # sonu \n'siz yarım satır
    r = wc.collect(today=D1)
    assert r["yazilan"] == "2026-11-10" and r["hostlar"][HOST]["kip"] == "tam"
    d = root / "2026-11-10"
    assert (d / ".tamam").exists()
    assert len(wc.read_gz_lines(d / HOST / "activity.jsonl.gz")) == 3     # yarım satır alınmadı
    m = json.loads((d / HOST / "manifest.json").read_text())
    assert m["kaynak_satir"] == 3 and m["yeniden_yazim"] is False

    extra = [row(T(10, 9, 6), 20), row(T(10, 9, 7), 20, "thunar", "ornek klasor")]
    write_src(src, BASE + [json.loads(partial)] + extra)          # yarım satır tamamlandı + 2 yeni
    r = wc.collect(today=D2)
    assert r["hostlar"][HOST]["kip"] == "delta" and r["hostlar"][HOST]["yeni_satir"] == 3
    assert len(wc.read_gz_lines(root / "2026-11-11" / HOST / "activity-yeni.jsonl.gz")) == 3
    assert wc.collect(today=D3)["yazilan"] is None                # değişiklik yok → klasör yok
    assert [p.name for p in wc.snapshots(root)] == ["2026-11-10", "2026-11-11"]


def test_ayni_gun_ikinci_kosu_ustune_yazmaz(env):
    src, root = env
    write_src(src, BASE)
    wc.collect(today=D1)
    first = (root / "2026-11-10" / HOST / "activity.jsonl.gz").read_bytes()
    write_src(src, BASE + [row(T(10, 10), 30)])
    assert wc.collect(today=D1)["yazilan"] == "2026-11-10-2"
    assert (root / "2026-11-10" / HOST / "activity.jsonl.gz").read_bytes() == first
    assert [p.name for p in wc.snapshots(root)] == ["2026-11-10", "2026-11-10-2"]


def test_deneme_hicbir_sey_yazmaz(env):
    src, root = env
    write_src(src, BASE)
    r = wc.collect(today=D1, dry_run=True)
    assert r["hostlar"][HOST]["kip"] == "tam" and r["yazilan"] is None
    assert not root.exists()


def test_yarim_klasor_okunmaz(env, conn):
    src, root = env
    write_src(src, BASE)
    wc.collect(today=D1)
    junk = root / ".2026-11-11.yaziliyor-123" / HOST
    junk.mkdir(parents=True)
    (junk / "activity.jsonl.gz").write_bytes(gzip.compress(jl([row(T(11, 9), 60)]).encode()))
    nodone = root / "2026-11-11" / HOST                          # .tamam'sız
    nodone.mkdir(parents=True)
    (nodone / "activity.jsonl.gz").write_bytes(gzip.compress(jl([row(T(11, 10), 60)]).encode()))
    st = ingest(conn)
    assert st["satir"] == 3 and st["yarim_klasor"] == 1


def test_bozuk_satir_nul_temizlenir_okunamayan_sayilir(env, conn):
    src, root = env
    text = jl(BASE[:1]) + "\x00\x00\x00" + json.dumps(BASE[1]) + "\n" + "{bozuk\n" + jl(BASE[2:])
    write_src(src, [], raw_text=text)
    r = wc.collect(today=D1)
    assert r["hostlar"][HOST]["bozuk"] == 1 and r["hostlar"][HOST]["kaynak_satir"] == 4
    st = ingest(conn)
    assert st["satir"] == 3 and st["bozuk"] == 1


def test_yeniden_yazimda_kayip_ve_kopya_yok(env, conn):
    """Laptop dosyayı baştan yazar: eski satırların bir kısmı gider, biri düzeltilir, yenisi eklenir."""
    src, root = env
    rows = [row(T(10, 9, i), 30, title=f"ornek {i}") for i in range(5)]
    write_src(src, rows)
    wc.collect(today=D1)
    fixed = dict(rows[4], title="ornek 4 duzeltildi")
    new = row(T(10, 9, 10), 30, title="ornek yeni")
    write_src(src, [rows[3], fixed, new])
    r = wc.collect(today=D2)
    h = r["hostlar"][HOST]
    assert h["kip"] == "tam" and h["yeniden_yazim"] is True and h["kaynakta_olmayan"] == 4  # 0,1,2 + eski 4
    assert (root / "2026-11-10" / HOST / "activity.jsonl.gz").exists()       # eski ham duruyor
    st = ingest(conn)
    assert st["satir"] == 6 and st["degisen"] == 1                          # 5 eski + 1 yeni, kopya yok
    titles = {t for a in events(conn, "pc_app") for t in json.loads(a["payload"])["basliklar"] for t in [t[0]]}
    assert "ornek 4 duzeltildi" in titles and "ornek 4" not in titles      # en yeni kopya kazanır
    n = conn.execute("SELECT count(*), count(DISTINCT external_id) FROM event").fetchone()
    assert n[0] == n[1]
    assert ingest(conn) == st                                                # tekrar koşu aynı


def test_yeniden_serilestirme_kopya_olay_uretmez(env, conn):
    """Aynı kayıtlar farklı anahtar sırasıyla yazılırsa: tam kopya alınır ama olaylar aynı kalır."""
    src, root = env
    write_src(src, BASE)
    wc.collect(today=D1)
    before = ingest(conn)
    write_src(src, [], raw_text="".join(json.dumps(dict(reversed(list(r.items())))) + "\n" for r in BASE))
    assert wc.collect(today=D2)["hostlar"][HOST]["yeniden_yazim"] is True
    after = ingest(conn)
    assert after["satir"] == before["satir"] == 3 and after["degisen"] == 0
    assert after["olay"] == before["olay"]


# ---- ingest -------------------------------------------------------------------------------------------------

def test_oturum_ve_uygulama_birlestirme(env, conn):
    src, _ = env
    rows = [
        row(T(10, 9, 0), 120, "kitty", "rush ornek-agent"),
        row(T(10, 9, 2), 40, "__idle__", ""),                    # kısa boşta: kitty koşusu sürer
        row(T(10, 9, 2, 40), 60, "kitty", "ornek kabuk"),
        row(T(10, 9, 3, 40), 60, "google-chrome", "Ornek Video - YouTube - Google Chrome"),
        row(T(10, 9, 4, 40), 600, "", ""),                       # 10 dk odak yok: oturum biter
        row(T(10, 9, 14, 40), 60, "google-chrome", "Ornek Video - YouTube - Google Chrome"),
    ]
    ev = [{"ts": int(T(10, 9)), "event": "start", "block": int(T(10, 9)), "duration": 3600, "weight": 1},
          {"ts": int(T(10, 9, 30)), "event": "pause", "block": int(T(10, 9)), "remaining": 1800},
          {"ts": int(T(10, 9, 40)), "event": "complete", "block": int(T(10, 9)), "duration": 3600, "elapsed": 3000},
          {"ts": int(T(10, 20)), "event": "reading_start", "session": int(T(10, 20))},
          {"ts": int(T(10, 20, 30)), "event": "reading_stop", "session": int(T(10, 20)), "elapsed": 1800}]
    write_src(src, rows, ev)
    wc.collect(today=D1)
    st = ingest(conn)
    assert (st["pc_session"], st["pc_app"], st["work_block"], st["reading"]) == (2, 3, 1, 1)
    s1 = json.loads(events(conn, "pc_session")[0]["payload"])
    assert s1["aktif_sn"] == 240 and s1["gecis"] == 1 and s1["uygulama"] == {"kitty": 180, "google-chrome": 60}
    app = events(conn, "pc_app")[0]
    assert app["title"] == "kitty" and json.loads(app["payload"])["odak"] == 2
    b = json.loads(events(conn, "work_block")[0]["payload"])
    assert b["sonuc"] == "tamam" and b["gecen_sn"] == 3000 and b["duraklatma"] == 1
    assert events(conn, "reading")[0]["end_utc"] is not None
    # FTS (yalnız özel DB): pencere başlığı aranabilir
    hit = conn.execute("SELECT count(*) FROM event_fts WHERE event_fts MATCH 'youtube'").fetchone()[0]
    assert hit == 2


def test_kimlik_yeni_veriyle_degismez_ve_gece_yarisi(env, conn):
    src, _ = env
    rows = [row(T(10, 23, 50), 300), row(T(10, 23, 55), 600)]            # gece yarısını aşan oturum
    write_src(src, rows)
    wc.collect(today=D1)
    ingest(conn)
    s = events(conn, "pc_session")[0]
    assert s["local_date"] == "2026-11-10" and s["tz_offset_min"] == 180
    ids = {r["external_id"] for r in conn.execute("SELECT external_id FROM event")}
    write_src(src, rows + [row(T(11, 0, 5), 60)])                        # oturum uzar
    wc.collect(today=D2)
    ingest(conn)
    assert {r["external_id"] for r in conn.execute("SELECT external_id FROM event")} == ids
    assert events(conn, "pc_session")[0]["end_utc"] == "2026-11-10T21:06:00Z"


# ---- analiz -------------------------------------------------------------------------------------------------

def test_kategori_kurallari():
    k = an.Kategorici([{"kategori": "ozel", "class": "google-chrome", "baslik": "ornekfirma"}])
    assert k("google-chrome", "Ornek Video - YouTube - Google Chrome") == "video"
    assert k("google-chrome", "Home / X - Google Chrome") == "sosyal"
    assert k("google-chrome", "Ornekfirma Panel - Google Chrome") == "ozel"        # ek kural önce
    assert k("google-chrome", "New Tab - Google Chrome") == "web-bos"
    assert k("google-chrome", "Rastgele Sayfa - Google Chrome") == "web-diger"
    assert k("kitty", "rush ornek-agent") == "agent"
    assert k("kitty", "~/ornek") == "terminal"
    assert k("zoom", "Toplanti") == "toplanti"
    assert k("bilinmez-uygulama", "x") == "diger"


def _analyze(src, rows, ev=()):
    write_src(src, rows, ev)
    wc.collect(today=D1)
    return an.analyze(wt.load(), an.Kategorici())


def test_gun_saat_bolme_ve_gece(env):
    src, _ = env
    res = _analyze(src, [row(T(10, 23, 30), 3600, "kitty", "ornek")])               # 23:30–00:30
    g = {r[0]: r for r in res["gunluk.tsv"][1]}
    assert g["2026-11-10"][1] == "30.0" and g["2026-11-11"][1] == "30.0"
    assert g["2026-11-11"][9] == "30.0"                                              # gece_dk
    gece = res["gece.tsv"][1]
    assert gece == [["2026-11-10", "30.0", "00:00", "00:30", "terminal:30", "0.0"]]        # önceki günün gecesi
    saat = {(r[0], r[1]): r[2] for r in res["saat_gun.tsv"][1]}
    assert saat[(2, 23)] == "30.0" and saat[(3, 0)] == "30.0"                      # Sal 23, Çar 00


def test_uzun_tek_pencere_gune_bolunur(env):
    src, _ = env
    res = _analyze(src, [row(T(10, 22, 0), 5 * 3600, "kitty", "ornek")])            # 22:00–03:00, tek pencere
    g = {r[0]: r for r in res["gunluk.tsv"][1]}
    assert g["2026-11-10"][11] == "120.0" and g["2026-11-11"][11] == "180.0"         # uzun_tek_pencere_dk ≤ aktif
    assert res["gece.tsv"][1][0][5] == "180.0"
    assert res["ozet.json"]["uzun_tek_pencere_sa"] == 5.0


def _work(start, minutes, video_at=None, video_min=0):
    out, t = [], start
    for i in range(minutes):
        if video_at is not None and i == video_at:
            out.append(row(t, video_min * 60, "google-chrome", "Ornek - YouTube - Google Chrome"))
            t += video_min * 60
        out.append(row(t, 60, "kitty", "ornek"))
        t += 60
    return out


def test_odak_blogu_kisa_ara_kalir_uzun_ara_boler(env):
    src, _ = env
    res = _analyze(src, _work(T(10, 9), 30, video_at=15, video_min=1))
    blocks = [r for r in res["odak_bloklari.tsv"][1] if r[0] == "tespit"]
    assert len(blocks) == 1 and blocks[0][4] == "31.0" and blocks[0][6] == "terminal"
    res = _analyze(src, _work(T(11, 9), 30, video_at=15, video_min=5))             # 5 dk video: ikiye böler
    blocks = [r for r in res["odak_bloklari.tsv"][1] if r[0] == "tespit" and r[1] == "2026-11-11"]
    assert blocks == []                                                              # 15 dk'lık iki parça < 25


def test_uzun_tek_pencere_odak_sayilmaz(env):
    src, _ = env
    rows = _work(T(10, 9, 0), 30) + [row(T(10, 9, 30), 3 * 3600, "kitty", "ornek")] + _work(T(10, 12, 30), 30)
    odak = [r for r in _analyze(src, rows)["odak_bloklari.tsv"][1] if r[0] == "tespit"]
    assert [(r[2], r[3]) for r in odak] == [("09:00", "09:30"), ("12:30", "13:00")]


def test_workmode_ortusmesi(env):
    src, _ = env
    b = int(T(10, 9))
    ev = [{"ts": b, "event": "start", "block": b, "duration": 3600, "weight": 1},
          {"ts": b + 1200, "event": "complete", "block": b, "duration": 3600, "elapsed": 1200}]
    res = _analyze(src, _work(T(10, 9), 30), ev)
    rows = res["odak_bloklari.tsv"][1]
    tespit = [r for r in rows if r[0] == "tespit"][0]
    assert tespit[8] == "20.0"
    assert [r[0] for r in rows if r[0].startswith("workmode")] == ["workmode-tamam"]


def test_yazim_yedekler_ve_ham_baslik_icermez(env):
    src, _ = env
    secret = "Gizli Ornek Baslik 12345"
    res = _analyze(src, [row(T(10, 9), 1800, "google-chrome", secret + " - Google Chrome")])
    d = an.out_dir()
    an.write(res, d, today=D1)
    first = (d / "gunluk.tsv").read_text()
    for name in an.CIKTILAR:
        assert secret.lower() not in (d / name).read_text().lower()
    an.write(res, d, today=D1)
    assert (d / "yedek" / "2026-11-10" / "gunluk.tsv").read_text() == first
    assert not list(d.glob(".*.yeni"))


# ---- tazelik ------------------------------------------------------------------------------------------------

def _evaluate(tmp_path, now):
    from akis import tazelik
    (tmp_path / "data").mkdir(exist_ok=True)
    c = db.connect(db.init_db(tmp_path / "c.sqlite"))
    with c:
        try:
            wt.ingest(c)
        except FileNotFoundError:
            pass
    c.close()
    return {k: v for k, v in tazelik.evaluate(tmp_path / "c.sqlite", now)["sorunlar"] if k.startswith("worktrack")}


def test_tazelik_worktrack(env, tmp_path):
    src, root = env
    now = dt.datetime(2026, 11, 10, 12, tzinfo=dt.timezone.utc)
    write_src(src, BASE)
    assert _evaluate(tmp_path, now) == {}                       # ilk ham kopyadan önce denetlenmez
    wc.collect(today=D1)
    assert _evaluate(tmp_path, now) == {}
    later = (src / HOST / "activity.jsonl").stat().st_mtime + 2 * 86400
    os.utime(src / HOST / "activity.jsonl", (later, later))     # kaynak güncellendi, kopya alınmadı
    p = _evaluate(tmp_path, dt.datetime(2026, 11, 15, tzinfo=dt.timezone.utc))
    assert set(p) == {f"worktrack-cekim-{HOST}", "worktrack-eski"}
    write_src(src, [BASE[2]])                                   # baştan yazım
    wc.collect(today=D2)
    p = _evaluate(tmp_path, now)
    assert f"worktrack-yeniden-{HOST}" in p
