"""WhatsApp giden mesajın yazanı: tuna | agent:<ad> | bilinmiyor (tamamen sentetik veri)."""

import datetime as dt
import json
import sqlite3

import pytest

from cfv import db
from cfv.sources import wa_yazan, whatsapp, whatsapp_kopru as wk

UTC = dt.timezone.utc
ME = "905550000000@s.whatsapp.net"


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    (tmp_path / "data" / "processed").mkdir(parents=True)
    return tmp_path / "data"


def store(i, ts, *, from_me=True, sender="Ben", text="selam", chat="905550000001@lid", ctype="dm", name="Ayşe"):
    return json.dumps({"ts": ts, "chatJid": chat, "chatType": ctype, "chatName": name, "senderJid": ME,
                       "senderName": sender, "fromMe": from_me, "text": text, "id": i}, ensure_ascii=False)


def write_raw(lines):
    wk.raw_dir().mkdir(parents=True, exist_ok=True)
    (wk.raw_dir() / "2026-11-13.jsonl").write_text("\n".join(lines) + "\n")


def test_agent_name():
    assert wa_yazan.agent_name("server-necati") == "server-necati"
    assert wa_yazan.agent_name("declared?:yazici-alarm") == "yazici-alarm"
    assert wa_yazan.agent_name("agent?:blueprint") == "blueprint"
    assert wa_yazan.agent_name("cron?:saglik.sh") == "cron:saglik.sh"
    assert wa_yazan.agent_name("ornek-agent?") == "ornek-agent"
    assert wa_yazan.store_agent({"fromMe": True, "senderName": "Ben"}) is None
    assert wa_yazan.store_agent({"fromMe": False, "senderName": "server-main"}) is None
    assert wa_yazan.store_agent({"fromMe": True, "senderName": "Örnek defter"}) == "Örnek defter"


def test_index_yazan(data):
    write_raw([
        store("T1", "2026-07-07T12:00:00Z"),                                         # köprünün ilk kaydı
        store("A1", "2026-07-08T09:00:00Z", sender="declared?:ornek-bot", text="[ornek-bot] rapor"),
        store("T2", "2026-07-08T10:00:00Z", text="[not] kendi notum"),
        store("E1", "2026-07-08T11:00:00Z", text="[ornek-bot] yankı"),
        store("G1", "2026-07-08T12:00:00Z", from_me=False, sender="Ayşe"),
        "bozuk satır",
    ])
    idx = wa_yazan.load(wk.raw_dir())
    assert idx.start == dt.datetime(2026, 7, 7, 12, tzinfo=UTC) and idx.known == {"ornek-bot"}
    t = dt.datetime(2026, 8, 1, tzinfo=UTC)
    assert idx.yazan("A1", t, "[ornek-bot] rapor") == "agent:ornek-bot"
    assert idx.yazan("T2", t, "[not] kendi notum") == "tuna"                    # önek agent adı değil
    assert idx.yazan("E1", t, "[ornek-bot] yankı") == "agent:ornek-bot"         # telefon yolu ama bilinen önek
    assert idx.yazan("YOK", dt.datetime(2026, 7, 1, tzinfo=UTC), "x") == "tuna"  # köprüden önce agent yolu yok
    assert idx.yazan("YOK", t, "merhaba") == "bilinmiyor"                       # köprü döneminde, store'da yok
    assert idx.yazan("YOK", t, "[ornek-bot] x") == "agent:ornek-bot"
    assert idx.yazan(None, t, None) == "bilinmiyor"
    empty = wa_yazan.load(data / "yok")
    assert empty.yazan("A1", t, "x") == "bilinmiyor"


def _chatstorage(path):
    """Sentetik WhatsApp ChatStorage.sqlite (yalnız ingest'in okuduğu sütunlar)."""
    path.parent.mkdir(parents=True)
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZSESSIONTYPE INT, ZPARTNERNAME TEXT, ZCONTACTJID TEXT);
        CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZMEMBERJID TEXT, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT);
        CREATE TABLE ZWAPROFILEPUSHNAME (ZJID TEXT, ZPUSHNAME TEXT);
        CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMEDIALOCALPATH TEXT, ZTITLE TEXT, ZLATITUDE REAL,
                                   ZLONGITUDE REAL);
        CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZSTANZAID TEXT, ZCHATSESSION INT, ZISFROMME INT,
                                 ZMESSAGETYPE INT, ZMESSAGEDATE REAL, ZTEXT TEXT, ZGROUPMEMBER INT, ZSTARRED INT,
                                 ZMEDIAITEM INT);
        INSERT INTO ZWACHATSESSION VALUES (1, 0, 'Ayşe', '905550000001@s.whatsapp.net');
        INSERT INTO ZWACHATSESSION VALUES (2, 1, 'Ekip', '1203@g.us');
    """)
    epoch = dt.datetime(2001, 1, 1, tzinfo=UTC)
    rows = [  # (pk, stanza, oturum, benden, zaman, metin)
        (1, "OLD", 1, 1, dt.datetime(2026, 6, 1, 9, tzinfo=UTC), "köprüden önce"),
        (2, "T1", 1, 1, dt.datetime(2026, 7, 7, 12, tzinfo=UTC), "selam"),
        (3, "A1", 1, 1, dt.datetime(2026, 7, 8, 9, tzinfo=UTC), "yarın uygun musun"),   # dışarıya öneksiz agent
        (4, "A2", 2, 1, dt.datetime(2026, 7, 8, 10, tzinfo=UTC), "[ornek-bot] rapor hazır"),
        (5, "U1", 1, 1, dt.datetime(2026, 7, 9, 9, tzinfo=UTC), "köprü kapalıyken"),
        (6, "IN1", 1, 0, dt.datetime(2026, 7, 9, 10, tzinfo=UTC), "gelen"),
    ]
    c.executemany("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,0,?,?,NULL,0,NULL)",
                  [(pk, sid, ses, me, (t - epoch).total_seconds(), txt) for pk, sid, ses, me, t, txt in rows])
    c.commit()
    c.close()


def _payloads(conn, kind):
    return {r[0].rpartition("/")[2]: json.loads(r[1]) for r in conn.execute(
        "SELECT e.external_id, e.payload FROM event e JOIN source s ON s.id=e.source_id WHERE s.kind=?", (kind,))}


def test_iphone_and_kopru_ingest_mark_writer(data):
    write_raw([
        store("T1", "2026-07-07T12:00:00Z", chat="905550000001@lid"),
        store("A1", "2026-07-08T09:00:00Z", sender="ornek-dis", text="yarın uygun musun"),
        store("A2", "2026-07-08T10:00:00Z", sender="declared?:ornek-bot", text="[ornek-bot] rapor hazır",
              chat="1203@g.us", ctype="group", name="Ekip"),
        store("IN1", "2026-07-09T10:00:00Z", from_me=False, sender="Ayşe"),
        # iPhone yedeğinden sonra (yalnız köprüde)
        store("K1", "2026-11-05T09:00:00Z", sender="declared?:ornek-bot", text="[ornek-bot] gece raporu"),
        store("K2", "2026-11-05T10:00:00Z", text="telefondan"),
    ])
    shared = data / "raw/iphone/extract-2026-11-01/AppDomainGroup-x"
    _chatstorage(shared / "ChatStorage.sqlite")
    conn = db.connect(data / "processed" / "cfv.sqlite")
    conn.executescript(db.schema_sql())
    for _ in range(2):                                       # idempotent: ikinci tur aynı sonucu verir
        with conn:
            s = whatsapp.ingest(conn, shared)
            k = wk.ingest(conn)
        assert (s["yazan_tuna"], s["yazan_agent"], s["yazan_bilinmiyor"], s["messages"]) == (2, 2, 1, 6)
        assert (k["mesaj"], k["agent"], k["yazan_tuna"]) == (2, 1, 1)
        ip = _payloads(conn, "whatsapp")
        assert {i: p.get("yazan") for i, p in ip.items()} == {
            "OLD": "tuna", "T1": "tuna", "A1": "agent:ornek-dis", "A2": "agent:ornek-bot", "U1": "bilinmiyor",
            "IN1": None}
        assert ip["A1"]["agent"] == "ornek-dis" and ip["A1"]["sender"] == "ornek-dis" and ip["A1"]["from_me"]
        assert "agent" not in ip["T1"] and ip["T1"]["sender"] == "ben"
        kp = _payloads(conn, "whatsapp-kopru")
        assert kp["K1"]["yazan"] == "agent:ornek-bot" and kp["K1"]["agent"] == "ornek-bot"
        assert kp["K2"]["yazan"] == "tuna" and "agent" not in kp["K2"]
        # agent'ın DM'i kişi önemine girmez: rolü agent_counterpart
        roles = dict(conn.execute(
            "SELECT substr(e.external_id, instr(e.external_id,'/')+1), group_concat(ep.role) FROM event e "
            "JOIN event_person ep ON ep.event_id=e.id GROUP BY e.id"))
        assert roles["A1"] == "agent_counterpart" and roles["T1"] == "counterpart" and roles["IN1"] == "counterpart"
        n = conn.execute("SELECT count(*) FROM event WHERE kind='whatsapp' AND " + wa_yazan.TUNA_SQL).fetchone()[0]
        assert n == 4                                        # OLD, T1, U1 (bilinmiyor Tuna sayılır), K2
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == 8


def test_chart_counts_only_tuna(data):
    from cfv import chart
    from cfv.ingest import Batch
    conn = db.connect(data / "processed" / "cfv.sqlite")
    conn.executescript(db.schema_sql())
    t = dt.datetime(2026, 11, 5, 9, tzinfo=UTC)
    with conn:
        b = Batch(conn, "whatsapp", data / "x", "t")
        b.event("a", "whatsapp", t, payload={"from_me": True, "yazan": "tuna"})
        b.event("u", "whatsapp", t, payload={"from_me": True, "yazan": "bilinmiyor"})
        b.event("b", "whatsapp", t, payload={"from_me": True, "yazan": "agent:x", "agent": "x"})
        b.event("c", "whatsapp", t, payload={"from_me": False})
    sent = chart.collect(conn)["Genel"]["WhatsApp (gönderdiğim)"]
    assert list(sent.values()) == [2]
