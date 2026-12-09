"""Instagram DM okuyucusu: dışa aktarım (mojibake onarımı, yalnız mesaj girdileri) + canlı defterler (sentetik)."""

import datetime as dt
import json
import zipfile

import pytest

from cfv import db
from cfv.sources import instagram as ig

UTC = dt.timezone.utc
OWNER = "Deneme Kişi"


def moji(s: str) -> str:
    return s.encode("utf-8").decode("latin-1")          # Meta'nın yazdığı biçim


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    return tmp_path / "data"


def ms(y, mo, d, h=12, mi=0):
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=UTC).timestamp() * 1000)


def make_zip(data, date="2026-11-15"):
    z = data / "raw" / f"instagram-{date}" / "_zips" / f"instagram-hesap-{date}-x.zip"
    z.parent.mkdir(parents=True)
    dm = {"participants": [{"name": moji("Ayşe Çelik")}, {"name": moji(OWNER)}], "title": moji("Ayşe Çelik"),
          "messages": [
              {"sender_name": moji(OWNER), "timestamp_ms": ms(2026, 11, 10, 9), "content": moji("günaydın")},
              {"sender_name": moji("Ayşe Çelik"), "timestamp_ms": ms(2026, 11, 10, 10), "content": moji("şöyle")},
              {"sender_name": moji("Ayşe Çelik"), "timestamp_ms": ms(2026, 11, 10, 10),
               "share": {"link": "https://example.invalid/p/1", "share_text": moji("ığüşöç")}},
              {"sender_name": moji("Ayşe Çelik"), "timestamp_ms": ms(2026, 11, 11), "photos": [{"uri": "a/b/c.jpg"}]},
          ]}
    grp = {"participants": [{"name": moji(OWNER)}, {"name": moji("Ayşe Çelik")}, {"name": "Bora"}],
           "title": "Kulüp", "messages": [
               {"sender_name": "Bora", "timestamp_ms": ms(2026, 11, 12), "content": "selam"},
               {"sender_name": moji("Ayşe Çelik"), "timestamp_ms": ms(2026, 11, 12, 13), "content": "hey"}]}
    other = {"participants": [{"name": "Cem"}, {"name": moji(OWNER)}], "title": "Cem",
             "messages": [{"sender_name": "Cem", "timestamp_ms": ms(2026, 11, 1), "content": "x"}]}
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("your_instagram_activity/messages/inbox/aysecelik_111/message_1.json", json.dumps(dm))
        zf.writestr("your_instagram_activity/messages/inbox/kulup_222/message_1.json", json.dumps(grp))
        zf.writestr("your_instagram_activity/messages/message_requests/cem_333/message_1.json", json.dumps(other))
        zf.writestr("security_and_login_information/login_and_profile_creation/login_activity.json",
                    "{ bu dosya okunursa json hatası verir")
    return z


def live_line(olay, **kw):
    return json.dumps({"olay": olay, **kw}, ensure_ascii=False)


TH = {"baslik": "Ayşe Çelik", "grup": False, "klasor": "PRIMARY", "kisiler": ["ayse.celik"]}


def test_fix_mojibake():
    assert ig.fix(moji("çığşöü İ")) == "çığşöü İ"
    assert ig.fix("zaten düzgün ı") == "zaten düzgün ı"
    assert ig.fix({"a": [moji("ş")]}) == {"a": ["ş"]}


def test_export_ingest(data):
    make_zip(data)
    conn = db.connect()
    conn.executescript(db.schema_sql())
    s = ig.ingest(conn)
    assert s["sohbet"] == 3 and s["mesaj"] == 7 and s["giden"] == 1 and s["grup"] == 2 and s["istek"] == 1
    rows = conn.execute("SELECT title, body, json_extract(payload,'$.type'), json_extract(payload,'$.from_me') "
                        "FROM event WHERE kind='instagram' ORDER BY start_utc, id").fetchall()
    assert ("Ayşe Çelik", "günaydın", "text", 1) in rows
    assert ("Ayşe Çelik", "https://example.invalid/p/1", "link", 0) in rows
    assert ("Ayşe Çelik", "[foto]", "foto", 0) in rows
    al = dict(conn.execute("SELECT alias, name FROM person_alias WHERE source_kind='instagram'").fetchall())
    assert al == {"t:111": "Ayşe Çelik", "t:333": "Cem", "ad:Bora": "Bora"}
    # grupta Ayşe'nin mesajı DM kişisine bağlanır (ad → t:111)
    n = conn.execute("SELECT count(*) FROM event_person ep JOIN person_alias pa ON pa.person_id=ep.person_id "
                     "WHERE pa.alias='t:111'").fetchone()[0]
    assert n == 4
    # sohbet adı FTS'e girmez, gövde girer
    assert conn.execute("SELECT count(*) FROM event_fts WHERE event_fts MATCH 'Kulüp'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM event_fts WHERE event_fts MATCH 'selam'").fetchone()[0] == 1
    assert ig.ingest(conn)["mesaj"] == 7                          # tekrar: çift yok
    assert conn.execute("SELECT count(*) FROM event WHERE kind='instagram'").fetchone()[0] == 7


def test_collect_and_live_ingest(data, tmp_path):
    make_zip(data)
    veri = tmp_path / "ig"
    veri.mkdir()
    old = live_line("yeni", thread_id="111", item_id="m0", ts=ms(2026, 11, 10), gonderen="ayse.celik",
                    metin="eski", tur="text", thread=TH)
    a = live_line("yeni", thread_id="111", item_id="m1", ts=ms(2026, 12, 1), gonderen="ayse.celik",
                  metin="merhaba", tur="text", thread=TH)
    b = live_line("yeni", thread_id="111", item_id="m2", ts=ms(2026, 12, 1, 13), gonderen="ben", metin="slm",
                  tur="text", thread=TH)
    (veri / "dm.jsonl").write_text(old + "\n" + a + "\n" + b + "\n" + a[:20])
    (veri / "edits.jsonl").write_text(live_line("duzenle", thread_id="111", item_id="m1", gonderen="ayse.celik",
                                                eski_metin="merhaba", yeni_metin="merhabalar", zaman=1) + "\n")
    (veri / "unsend.jsonl").write_text(
        live_line("geri_al", thread_id="111", item_id="m3", gonderen="ayse.celik", metin="pardon", tur="text",
                  mesaj_ts=ms(2026, 12, 2)) + "\n")
    day = dt.date(2026, 12, 2)
    assert ig.collect(veri, today=day, dry_run=True)["yeni"] == 5
    assert not ig.live_raw_dir().exists()
    assert ig.collect(veri, today=day)["yeni"] == 5
    assert ig.collect(veri, today=day)["yeni"] == 0               # artımlı
    ig.state_path().unlink()
    assert ig.collect(veri, today=day)["zaten_var"] == 5          # durum kaybolsa da çift yok
    conn = db.connect()
    conn.executescript(db.schema_sql())
    ig.ingest(conn)
    s = ig.ingest_live(conn)
    assert s["mesaj"] == 3 and s["disaktarimdan_eski"] == 1 and s["duzenlenen"] == 1 and s["geri_alinan"] == 1
    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT body, json_extract(payload,'$.ilk_metin'), json_extract(payload,'$.geri_alindi') FROM event e "
        "JOIN source s ON s.id=e.source_id WHERE s.kind='instagram-canli'")}
    assert rows["merhabalar"] == ("merhaba", None) and rows["pardon"] == (None, 1)
    # kullanıcı adı canlıdan bilinince dışa aktarım ve canlı aynı kişiye bağlanır, t:111 ek alias olur
    ig.ingest(conn)
    pids = {r[0] for r in conn.execute("SELECT person_id FROM person_alias WHERE alias IN ('ayse.celik','t:111')")}
    assert len(pids) == 1
    assert conn.execute("SELECT count(DISTINCT ep.person_id) FROM event_person ep JOIN event e ON e.id=ep.event_id "
                        "WHERE json_extract(e.payload,'$.chat_id')='111'").fetchone()[0] == 1


def test_new_export_replaces_old(data):
    make_zip(data)
    conn = db.connect()
    conn.executescript(db.schema_sql())
    ig.ingest(conn)
    make_zip(data, "2026-12-20")
    s = ig.ingest(conn)
    assert s["eski_disaktarim_silinen"] == 7
    assert conn.execute("SELECT count(*) FROM event WHERE kind='instagram'").fetchone()[0] == 7


def test_izleme(data):
    from cfv.sources import instagram_izleme as iz
    z = make_zip(data)

    def rec(ts, user):
        return {"timestamp": ts, "media": [], "fbid": "1", "label_values": [
            {"label": "URL", "value": "https://example.invalid/x", "href": "https://example.invalid/x"},
            {"label": "Caption", "value": "gizli kalmalı"},
            {"title": "Owner", "dict": [{"dict": [{"label": "URL", "value": "u"}, {"label": "Name", "value": "N"},
                                                 {"label": "Username", "value": user}], "title": ""}]}]}
    with zipfile.ZipFile(z, "a") as zf:
        zf.writestr("ads_information/ads_and_topics/videos_watched.json",
                    json.dumps([rec(1762900000, "Hesap.A"), rec(1762900000, "Hesap.A"), rec(1762900500, "b")]))
        zf.writestr("your_instagram_activity/saved/saved_posts.json", json.dumps([rec(1500000000, "c")]))
        zf.writestr("your_instagram_activity/story_interactions/stories_viewed.json",
                    json.dumps([{"timestamp": 1762900100, "label_values": []}]))
    conn = db.connect()
    conn.executescript(db.schema_sql())
    s = iz.ingest(conn)
    assert s["izleme_video"]["n"] == 3 and s["kaydetme_gonderi"]["n"] == 1 and s["izleme_hikaye"]["hesapsiz"] == 1
    assert s["izleme_gonderi"] is None
    rows = conn.execute("SELECT e.kind, json_extract(payload,'$.tur'), json_extract(payload,'$.hesap'), title, body "
                        "FROM event e JOIN source s ON s.id=e.source_id WHERE s.kind='instagram-izleme'").fetchall()
    assert ("izleme", "video", "hesap.a", None, None) in rows and ("kaydetme", "gonderi", "c", None, None) in rows
    assert "gizli" not in json.dumps(rows)
    assert iz.ingest(conn)["izleme_video"]["n"] == 3
    assert conn.execute("SELECT count(*) FROM event WHERE kind IN ('izleme','kaydetme')").fetchone()[0] == 5
