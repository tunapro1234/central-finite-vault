"""sources/zepp.py (uygulama yedeği): gün damgasından yalnız takvim günü alınır, saatler İstanbul gece yarısına göre.

Zepp'in gün damgası (sleepStage.currentDate, activitySummary.dayTimestamp) uygulamanın saat dilimindeki gece
yarısıdır (ör. America/Chicago → 05:00Z/06:00Z); saatin dakikaları ise İstanbul gece yarısına göre. @1 damgayı gün
başı sayıp uykuyu 8–9 sa ileri yazıyordu. Veriler sentetik.
"""

import datetime as dt
import json
import os
import sqlite3
import time

import pytest

from cfv import db
from cfv.sources import zepp

UTC = dt.timezone.utc


def utc(*a) -> int:
    return int(dt.datetime(*a, tzinfo=UTC).timestamp())


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    c = db.connect(db.init_db(tmp_path / "t.sqlite"))
    c.row_factory = sqlite3.Row
    yield c
    c.close()


def make_docs(tmp_path, nights=(), days=(), workouts=()):
    """Documents/<kullanıcı-id>/ altında asgari Zepp DB'leri.
    nights: (currentDate, [(sleepType, startMin, endMin), ...]); days: (dateStr, dayTimestamp, timeZone, steps);
    workouts: (dataId, startUTC_s, endUTC_s, src_tz, ortalama_boylam|None)."""
    docs = tmp_path / "Documents"
    u = docs / "1234567"
    u.mkdir(parents=True)
    core = sqlite3.connect(u / "HMCorePersistanceDatabaseV1.sqlite")
    core.executescript("""
        CREATE TABLE sleepStage (rowID INTEGER PRIMARY KEY, currentDate INTEGER, sleepType INTEGER,
                                 startTime INTEGER, endTime INTEGER);
        CREATE TABLE activitySummary (rowID INTEGER PRIMARY KEY, dayTimestamp INTEGER, dateStr TEXT, timeZone TEXT,
            stepCount INTEGER, stepDistance INTEGER, stepCalories INTEGER, walkTime INTEGER, runTime INTEGER,
            restHeartRate INTEGER, todayMaxHR INTEGER, stepGoal INTEGER);""")
    for cd, stages in nights:
        core.executemany("INSERT INTO sleepStage (currentDate, sleepType, startTime, endTime) VALUES (?,?,?,?)",
                         [(cd, t, s, e) for t, s, e in stages])
    for ds, ts, tz, steps in days:
        core.execute("INSERT INTO activitySummary (dayTimestamp, dateStr, timeZone, stepCount) VALUES (?,?,?,?)",
                     (ts, ds, tz, steps))
    core.commit()
    core.close()
    if workouts:
        hm = sqlite3.connect(u / "healthMatrix.sqlite")
        hm.executescript("""
            CREATE TABLE DataSource (sourceId INTEGER PRIMARY KEY, timeZone TEXT NOT NULL);
            CREATE TABLE Samples (dataId INTEGER PRIMARY KEY, dataSourceId INTEGER, startDate INTEGER, endDate INTEGER);
            CREATE TABLE Workout (dataId INTEGER PRIMARY KEY, activityType INTEGER, duration REAL);
            CREATE TABLE WorkoutLocation (activityId INTEGER, longitude REAL);""")
        for i, (did, a, b, tz, lon) in enumerate(workouts, 1):
            hm.execute("INSERT INTO DataSource VALUES (?,?)", (i, tz))
            hm.execute("INSERT INTO Samples VALUES (?,?,?,?)", (did, i, a * 1000, b * 1000))
            hm.execute("INSERT INTO Workout VALUES (?,?,?)", (did, 6, b - a))
            if lon is not None:
                hm.executemany("INSERT INTO WorkoutLocation VALUES (?,?)", [(did, lon), (did, lon)])
        hm.commit()
        hm.close()
    return docs


def events(conn, kind):
    return conn.execute("SELECT external_id, start_utc, end_utc, tz_offset_min, local_date, title, payload "
                        "FROM event WHERE kind=? ORDER BY external_id", (kind,)).fetchall()


# Bilinen gece: 14→15 Ocak 2025, İstanbul 22:30 → 07:00. Uygulamanın damgası Chicago gece yarısı (CST, 06:00Z).
NIGHT = [(4, -90, 419), (2, -90, 99), (5, 100, 219), (3, 220, 339), (1, 340, 349), (2, 350, 419)]


def test_bilinen_uyku_istanbul_saatine_duser(conn, tmp_path):
    docs = make_docs(tmp_path, nights=[(utc(2025, 1, 15, 6), NIGHT)])
    assert zepp.ingest(conn, docs)["sleeps"] == 1
    (r,) = events(conn, "sleep")
    assert r["start_utc"] == "2025-01-14T19:30:00Z"  # 22:30 İstanbul (@1: 2025-01-15T04:30Z = 07:30 İstanbul)
    assert r["end_utc"] == "2025-01-15T04:00:00Z"    # 07:00 İstanbul
    assert r["tz_offset_min"] == 180
    assert r["local_date"] == "2025-01-15"            # uyanılan gün (health/zepp_cloud kapsama anahtarı)
    assert r["title"] == "uyku 8s 20dk"


@pytest.mark.parametrize("current_date", [
    utc(2025, 3, 9, 6),    # Chicago gece yarısı, ABD yaz saatine geçiş günü (CST, UTC−6)
    utc(2025, 3, 9, 8),    # Los Angeles gece yarısı, aynı gün (PST, UTC−8)
    utc(2025, 3, 8, 21),   # İstanbul gece yarısı: UTC'de önceki gün (UTC gün sınırı)
])
def test_dst_ve_utc_siniri_ayni_gece(conn, tmp_path, current_date):
    """Damganın dilimi ne olursa olsun (yaz saati günü, UTC'de önceki güne düşen 21:00Z) aynı İstanbul gecesi."""
    docs = make_docs(tmp_path, nights=[(current_date, [(4, -60, 419)])])
    zepp.ingest(conn, docs)
    (r,) = events(conn, "sleep")
    assert (r["start_utc"], r["end_utc"], r["local_date"]) == (
        "2025-03-08T20:00:00Z", "2025-03-09T04:00:00Z", "2025-03-09")


def test_dst_sonrasi_chicago_cdt(conn, tmp_path):
    """ABD yaz saatinden sonra damga 05:00Z'ye kayar; İstanbul saatleri kaymaz."""
    docs = make_docs(tmp_path, nights=[(utc(2025, 3, 10, 5), [(4, -60, 419)])])
    zepp.ingest(conn, docs)
    (r,) = events(conn, "sleep")
    assert (r["start_utc"], r["end_utc"], r["local_date"]) == (
        "2025-03-09T20:00:00Z", "2025-03-10T04:00:00Z", "2025-03-10")


def test_istanbul_yaz_saati_zoneinfo_ile(conn, tmp_path):
    """Gün başı sabit +3 değil, ZoneInfo: Türkiye 2015'te yaz saati uyguluyordu (29 Mart 03:00'te +2 → +3)."""
    docs = make_docs(tmp_path, nights=[(utc(2015, 3, 29, 5), [(4, -60, 419)])])
    zepp.ingest(conn, docs)
    (r,) = events(conn, "sleep")
    assert r["start_utc"] == "2015-03-28T21:00:00Z"  # gece yarısı +2 → 22:00Z, −60 dk
    assert r["end_utc"] == "2015-03-29T05:00:00Z"    # 22:00Z + 420 dk (geçen gerçek dakika)
    assert r["tz_offset_min"] == 180                  # uyanış anında +3


def test_makine_saat_diliminden_bagimsiz(conn, tmp_path, monkeypatch):
    docs = make_docs(tmp_path, nights=[(utc(2025, 1, 15, 6), NIGHT)],
                     days=[("2025-01-15", utc(2025, 1, 15, 6), "-18000", 9000)])
    eski = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "America/Chicago"
        time.tzset()
        zepp.ingest(conn, docs)
    finally:
        if eski is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = eski
        time.tzset()
    (r,) = events(conn, "sleep")
    assert (r["start_utc"], r["end_utc"]) == ("2025-01-14T19:30:00Z", "2025-01-15T04:00:00Z")


def test_gun_olayi_istanbul_gece_yarisinda(conn, tmp_path):
    docs = make_docs(tmp_path, days=[("2025-01-15", utc(2025, 1, 15, 6), "-18000", 9000),
                                     ("2026-09-28", utc(2026, 9, 27, 21), "10800", 7000),
                                     ("2015-03-29", utc(2015, 3, 29, 5), "-18000", 5000)])
    assert zepp.ingest(conn, docs)["days"] == 3
    rows = {r["local_date"]: r for r in events(conn, "zepp_day")}
    assert (rows["2025-01-15"]["start_utc"], rows["2025-01-15"]["end_utc"], rows["2025-01-15"]["tz_offset_min"]) == (
        "2025-01-14T21:00:00Z", "2025-01-15T21:00:00Z", 180)  # @1: 06:00Z, ofset −300
    assert rows["2026-09-28"]["start_utc"] == "2026-09-27T21:00:00Z"
    # İstanbul yaz saatine geçiş günü 23 sa: +2 gece yarısı → ertesi +3 gece yarısı
    assert (rows["2015-03-29"]["start_utc"], rows["2015-03-29"]["end_utc"], rows["2015-03-29"]["tz_offset_min"]) == (
        "2015-03-28T22:00:00Z", "2015-03-29T21:00:00Z", 120)


def test_egzersiz_ofseti_gps_ile(conn, tmp_path):
    """Kaynağın dilimi uygulama ayarıdır: GPS İstanbul'u gösteriyorsa ZEPP_TZ; GPS dilimle uyuşuyorsa dilim korunur."""
    a = utc(2026, 3, 3, 5, 30)        # 08:30 İstanbul; Chicago'ya göre 2 Mart 23:30
    b = utc(2026, 5, 2, 17)           # Teksas'ta 12:00 CDT
    c = utc(2026, 3, 7, 6, 45)        # GPS yok → ZEPP_TZ
    docs = make_docs(tmp_path, workouts=[(1, a, a + 1200, "America/Chicago", 28.9),
                                         (2, b, b + 1800, "America/Chicago", -95.4),
                                         (3, c, c + 600, "America/Chicago", None)])
    assert zepp.ingest(conn, docs)["workouts"] == 3
    rows = {r["external_id"]: r for r in events(conn, "workout")}
    assert (rows["workout/1"]["tz_offset_min"], rows["workout/1"]["local_date"]) == (180, "2026-03-03")
    assert rows["workout/1"]["start_utc"] == "2026-03-03T05:30:00Z"  # mutlak an değişmez
    assert (rows["workout/2"]["tz_offset_min"], rows["workout/2"]["local_date"]) == (-300, "2026-05-02")
    assert rows["workout/3"]["tz_offset_min"] == 180


def test_stamp_date():
    assert zepp.stamp_date(utc(2025, 1, 15, 6)) == dt.date(2025, 1, 15)
    assert zepp.stamp_date(utc(2026, 9, 27, 21)) == dt.date(2026, 9, 28)
    assert zepp.stamp_date(utc(2026, 3, 9, 7)) == dt.date(2026, 3, 9)


def test_importer_surumu():
    assert zepp.IMPORTER == "cfv.sources.zepp@2"


# --- dönem → saat dilimi tablosu (CFV_DATA/config/zepp-tz.json; repo dışı, burada sentetik) ---

def write_table(rows):
    p = db.data_dir() / "config" / "zepp-tz.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows))
    return p


def test_tablo_yoksa_istanbul(conn):
    t = zepp.TzTable.load()
    assert t.periods == [] and t.day(dt.date(2025, 4, 20)) is zepp.ZEPP_TZ


def test_tablo_uyanilan_gune_gore_secer(conn, tmp_path):
    write_table([{"from": "2025-04-20", "to": "2025-04-21", "tz": "America/New_York"}])
    stages = [(4, -120, 419)]  # yerel 22:00 → 07:00
    docs = make_docs(tmp_path, nights=[(utc(2025, 4, 19, 5), stages),    # tablodan önce: İstanbul
                                       (utc(2025, 4, 20, 5), stages),    # tablo başı (uyanılan gün dahil)
                                       (utc(2025, 4, 21, 5), stages),    # tablo sonu (dahil)
                                       (utc(2025, 4, 22, 5), stages)],   # sonrası: İstanbul
                     days=[("2025-04-20", utc(2025, 4, 20, 5), "-18000", 8000)],
                     workouts=[(7, utc(2025, 4, 20, 14), utc(2025, 4, 20, 15), "America/Chicago", None)])
    st = zepp.ingest(conn, docs)
    assert (st["tz_periods"], st["sleeps_other_tz"]) == (1, 2)
    rows = {r["local_date"]: r for r in events(conn, "sleep")}
    assert (rows["2025-04-19"]["start_utc"], rows["2025-04-19"]["tz_offset_min"]) == ("2025-04-18T19:00:00Z", 180)
    # New York gece yarısı (EDT, UTC−4): 20 Nisan 04:00Z; −120 dk → 19 Nisan 22:00 EDT
    assert (rows["2025-04-20"]["start_utc"], rows["2025-04-20"]["end_utc"]) == (
        "2025-04-20T02:00:00Z", "2025-04-20T11:00:00Z")
    assert rows["2025-04-20"]["tz_offset_min"] == -240
    assert json.loads(rows["2025-04-20"]["payload"])["tz"] == "America/New_York"
    assert rows["2025-04-21"]["start_utc"] == "2025-04-21T02:00:00Z"
    assert (rows["2025-04-22"]["start_utc"], rows["2025-04-22"]["tz_offset_min"]) == ("2025-04-21T19:00:00Z", 180)
    assert "tz" not in json.loads(rows["2025-04-22"]["payload"])
    (d,) = events(conn, "zepp_day")
    assert (d["start_utc"], d["end_utc"], d["tz_offset_min"]) == ("2025-04-20T04:00:00Z", "2025-04-21T04:00:00Z", -240)
    (w,) = events(conn, "workout")  # GPS yok → kaynağın Chicago'su değil, tablonun New York'u
    assert (w["tz_offset_min"], w["local_date"]) == (-240, "2025-04-20")


def test_tablo_gecersizse_sessiz_gecmez(conn):
    write_table([{"from": "2025-04-20", "to": "2025-04-25", "tz": "America/Chicago"},
                 {"from": "2025-04-25", "to": "2025-04-28", "tz": "America/New_York"}])
    with pytest.raises(ValueError, match="çakışıyor"):
        zepp.TzTable.load()
    write_table([{"from": "2025-04-25", "to": "2025-04-20", "tz": "America/Chicago"}])
    with pytest.raises(ValueError, match="to < from"):
        zepp.TzTable.load()
    write_table([{"from": "2025-04-20", "to": "2025-04-25", "tz": "Mars/Olympus"}])
    with pytest.raises(Exception):
        zepp.TzTable.load()


def test_tablo_an_sinirlari():
    t = zepp.TzTable([(dt.date(2025, 4, 20), dt.date(2025, 4, 21), zepp.ZoneInfo("America/New_York"))])
    ny_bas = dt.datetime(2025, 4, 20, 4, tzinfo=UTC)   # 20 Nisan 00:00 EDT
    ny_son = dt.datetime(2025, 4, 22, 4, tzinfo=UTC)   # 22 Nisan 00:00 EDT (hariç)
    assert t.at(ny_bas).key == "America/New_York"
    assert t.at(ny_bas - dt.timedelta(seconds=1)) is zepp.ZEPP_TZ
    assert t.at(ny_son - dt.timedelta(seconds=1)).key == "America/New_York"
    assert t.at(ny_son) is zepp.ZEPP_TZ
