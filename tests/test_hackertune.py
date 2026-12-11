"""hackertune: HT watch tablosu kopyası (cfv.hackertune_cek) + video-izleme olayları (cfv.sources.hackertune).

Tüm veri uydurma: uid'ler, video kimlikleri, başlıklar ve kanallar sentetik.
"""

import datetime as dt
import gzip
import json
import sqlite3
import stat

import pytest

from cfv import db
from cfv import hackertune_cek as cek
from cfv.sources import hackertune as ht
from cfv.timeutil import DEFAULT_TZ

BEN, OBUR = "a" * 32, "b" * 32
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15"
LINUX = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"


def ts(gun, hm):
    h, m = map(int, hm.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(gun), dt.time(h, m), DEFAULT_TZ).timestamp()


def ytdb(p, rows):
    c = sqlite3.connect(p)
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE videos (vid TEXT PRIMARY KEY, source TEXT, title TEXT, channel TEXT, duration INTEGER, card TEXT);
    CREATE TABLE watch (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, vid TEXT, mode TEXT, started_at REAL,
                        updated_at REAL, pos REAL, dur REAL, seconds REAL DEFAULT 0, hidden_s REAL DEFAULT 0, ua TEXT);
    """)
    c.executemany("INSERT INTO videos VALUES (?,?,?,?,?,?)", [
        ("vid00000001", "search", "Lecture 3: Ornek Konu", "Ornek Universite", 3000, json.dumps({"content_type": "lecture"})),
        ("vid00000002", "ht", "Kedi derlemesi", "Ornek Kanal", 600, json.dumps({"content_type": "explainer"})),
        ("vid00000003", "sub", "Sentetik Mekanik: kiris tasarimi", "Baska Kanal", 900, None),
    ])
    c.executemany("INSERT INTO watch(uid,vid,mode,started_at,updated_at,pos,dur,seconds,hidden_s,ua) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    (tmp_path / "data" / "config").mkdir(parents=True)
    (tmp_path / "data" / "config" / "hackertune.json").write_text(json.dumps({"uid": [BEN]}))
    src = tmp_path / "yt.db"
    ytdb(src, [
        (BEN, "vid00000001", "video", ts("2026-01-02", "10:00"), ts("2026-01-02", "10:40"), 2400, 3000, 1800, 0, LINUX),
        (BEN, "vid00000002", "video", ts("2026-01-02", "21:00"), ts("2026-01-02", "21:10"), 600, 600, 540, 120, IPHONE),
        (BEN, "vid00000003", "audio", ts("2026-01-03", "08:00"), ts("2026-01-03", "08:15"), 900, 900, 900, 900, IPHONE),
        (BEN, "vid00000002", "video", ts("2026-01-04", "09:00"), ts("2026-01-04", "09:05"), 300, 600, 300, 0, None),
        (OBUR, "vid00000002", "video", ts("2026-01-02", "11:00"), ts("2026-01-02", "11:30"), 600, 600, 600, 0, LINUX),
    ])
    return src, tmp_path / "data" / "raw" / "hackertune"


def sinif():
    # öğrenme listesinden gelmiş gibi: "sentetik mekanik" konusu
    return ht.Siniflayici(extra=[{"kategori": "video-ders", "class": None, "baslik": "sentetik mekanik"}])


def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(db.schema_sql())
    return c


def test_cihaz():
    assert ht.cihaz(IPHONE) == "iphone"
    assert ht.cihaz(LINUX) == "linux"
    assert ht.cihaz(None) == "?"
    assert ht.cihaz("Mozilla/5.0 (Linux; Android 14)") == "android"


def test_siniflayici_worktrack_kurali():
    s = sinif()
    assert s.kategori({"baslik": "Lecture 3: Ornek Konu", "kanal": "X"}) == "video-ders"      # EGITIM
    assert s.kategori({"baslik": "Kedi derlemesi", "kanal": "Ornek Kanal"}) == "video"
    assert s.kategori({"baslik": "Sentetik Mekanik: kiris", "kanal": None}) == "video-ders"   # öğrenme listesi
    assert s.kategori({"baslik": "Bir video", "kanal": "Khan Academy"}) == "video-ders"       # kanal adı da bakılır


def test_collect_yalniz_uid_bugun_haric_izinler(env):
    src, root = env
    st = cek.collect(src, root, today=dt.date(2026, 1, 4))
    assert st["gun"] == 2 and st["oturum"] == 3 and st["bugun_atlandi"] == 1 and st["yeni"] == 2
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    f = next((root / "2026-01-02").glob("izleme-*.json.gz"))
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    doc = json.loads(gzip.decompress(f.read_bytes()))
    assert doc["tarih"] == "2026-01-02" and len(doc["oturumlar"]) == 2           # öbür kullanıcı yok
    assert all("uid" not in o for o in doc["oturumlar"])
    assert {o["cihaz"] for o in doc["oturumlar"]} == {"linux", "iphone"}
    # ikinci koşu aynı içerik → yazmaz
    st2 = cek.collect(src, root, today=dt.date(2026, 1, 4))
    assert st2["yeni"] == 0 and st2["ayni"] == 2


def test_collect_append_only(env):
    src, root = env
    cek.collect(src, root, today=dt.date(2026, 1, 3))
    c = sqlite3.connect(src)
    c.execute("UPDATE watch SET seconds=seconds+60 WHERE vid='vid00000002' AND uid=?", (BEN,))
    c.commit()
    c.close()
    st = cek.collect(src, root, today=dt.date(2026, 1, 3))
    assert st["yeni"] == 1
    assert len(list((root / "2026-01-02").glob("izleme-*.json.gz"))) == 2       # eskisi kalır


def test_kaynak_db_salt_okur(env):
    src, root = env
    once = src.read_bytes()
    cek.collect(src, root, today=dt.date(2026, 1, 5))
    assert src.read_bytes() == once


def test_uid_yoksa_atla(env, tmp_path):
    src, root = env
    (tmp_path / "data" / "config" / "hackertune.json").unlink()
    with pytest.raises(FileNotFoundError):
        cek.collect(src, root)


def test_ingest(env):
    src, root = env
    cek.collect(src, root, today=dt.date(2026, 1, 5))
    c = conn()
    st = ht.ingest(c, root, sinif=sinif())
    assert st["olay"] == 4
    rows = c.execute("SELECT external_id, kind, title, payload FROM event ORDER BY start_utc").fetchall()
    assert {r[1] for r in rows} == {"video-izleme"}
    p = [json.loads(r[3]) for r in rows]
    assert [x["ders"] for x in p] == [True, False, True, False]
    assert p[0]["kanal"] == "Ornek Universite" and p[0]["izlenen_dk"] == 30.0
    assert rows[0][2] == "Lecture 3: Ornek Konu"
    assert st["ders_dk"] == 45.0 and st["izlenen_dk"] == 59.0
    # yeniden ingest çift yazmaz
    ht.ingest(c, root, sinif=sinif())
    assert c.execute("SELECT COUNT(*) FROM event").fetchone()[0] == 4


def test_rejim_notu():
    assert ht.rejim_notlari("2026-12-10") == []
    assert [r["ad"] for r in ht.rejim_notlari("2026-12-11")] == ["yt-kota", "ht-vekil"]


def test_analiz_tablolar_baslik_yok(env, tmp_path):
    src, root = env
    cek.collect(src, root, today=dt.date(2026, 1, 5))
    out = tmp_path / "out"
    st = cek.analiz(root, out, sinif=sinif())
    assert st["oturum"] == 4 and st["ders_dk"] == 45.0
    gun = (out / "gunluk.tsv").read_text().splitlines()
    assert gun[0].split("\t") == list(cek.GUN_SUTUN)
    g2 = dict(zip(cek.GUN_SUTUN, gun[1].split("\t")))
    assert g2["gun"] == "2026-01-02" and g2["ders_dk"] == "30.0" and g2["ders_disi_dk"] == "9.0"
    assert g2["telefon_dk"] == "9.0" and g2["bilgisayar_dk"] == "30.0" and g2["arka_plan_dk"] == "2.0"
    for ad in ("gunluk.tsv", "oturumlar.tsv", "ozet.json"):
        b = (out / ad).read_text()
        assert "Ornek" not in b and "Kedi" not in b and "Sentetik" not in b
        assert stat.S_IMODE((out / ad).stat().st_mode) == 0o600


def test_etkin_mod_ve_on_plan():
    o = {"mod": "audio", "izlenen_sn": 600, "arka_plan_sn": 60, "cihaz": "iphone"}
    assert ht.etkin_mod(o) == "video"                                  # ekranda izlenmiş, audio yazılmış
    assert ht.on_plan_sn(o) == 540
    assert ht.etkin_mod({**o, "arka_plan_sn": 580}) == "audio"         # gerçekten ekran kapalı dinleme
    assert ht.etkin_mod({**o, "arka_plan_sn": 0, "cihaz": "?"}) == "audio"   # UA'sız eski satır: hidden bilinmiyor
    assert ht.etkin_mod({"mod": "audio", "izlenen_sn": 0, "cihaz": "iphone"}) == "audio"
    assert ht.cihaz("HackerTuneApp/1.0") == "android"


def test_analiz_etkin_mod(env, tmp_path):
    src, root = env
    c = sqlite3.connect(src)
    c.execute("INSERT INTO watch(uid,vid,mode,started_at,updated_at,pos,dur,seconds,hidden_s,ua) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (BEN, "vid00000002", "audio", ts("2026-01-03", "12:00"), ts("2026-01-03", "12:10"), 600, 600, 600, 30, IPHONE))
    c.commit()
    c.close()
    cek.collect(src, root, today=dt.date(2026, 1, 4))
    out = tmp_path / "out"
    cek.analiz(root, out, sinif=sinif())
    g = [dict(zip(cek.GUN_SUTUN, r.split("\t"))) for r in (out / "gunluk.tsv").read_text().splitlines()[1:]]
    g3 = next(x for x in g if x["gun"] == "2026-01-03")
    assert g3["video_dk"] == "10.0" and g3["ses_dk"] == "15.0" and g3["on_plan_dk"] == "9.5"
    ot = [dict(zip(cek.OTURUM_SUTUN, r.split("\t"))) for r in (out / "oturumlar.tsv").read_text().splitlines()[1:]]
    assert {(x["ham_mod"], x["mod"]) for x in ot if x["gun"] == "2026-01-03"} == {("audio", "audio"), ("audio", "video")}
