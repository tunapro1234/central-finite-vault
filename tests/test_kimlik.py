"""cfv.kimlik: kaynaklar arası kişi eşleştirme + kalıcı uid (sentetik veri)."""

from __future__ import annotations

import json
import os
import plistlib
import sqlite3
import stat

import pytest

from cfv import db, kimlik
from cfv.ingest import put_attrs
from cfv.sources import photos, whatsapp


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CFV_KIMLIK", str(tmp_path / "data/config/kimlik.sqlite"))
    monkeypatch.setenv("CFV_SITE_DECISIONS", str(tmp_path / "site-decisions.sqlite"))
    kendi = tmp_path / "kendi.json"
    kendi.write_text(json.dumps({"adlar": ["Deniz Örnek"]}))
    monkeypatch.setenv("CFV_SITE_KENDI", str(kendi))
    c = db.connect(tmp_path / "cfv.sqlite")
    c.executescript(db.schema_sql())
    return c


def person(c, name, *aliases):
    pid = c.execute("INSERT INTO person (display_name) VALUES (?)", (name,)).lastrowid
    for sk, al in aliases:
        c.execute("INSERT INTO person_alias VALUES (?,?,?,?)", (pid, sk, al, name))
    return pid


def uid(c, sk, al):
    r = c.execute("SELECT uid FROM person_uid WHERE source_kind=? AND alias=?", (sk, al)).fetchone()
    return r[0] if r else None


def methods(c):
    return {((r[0], r[1]), (r[2], r[3])): r[4] for r in c.execute("SELECT * FROM person_match")}


def test_lid_phone_contacts_photos_one_uid(conn):
    # rehber kaydı (guid) + numarası; WhatsApp'ta numara JID'i ayrı kişi, LID ayrı kişi; Fotoğraflar'da yüz
    person(conn, "Aslı Kaya", ("contacts", "G1"), ("phone", "+900001112233"))
    person(conn, "Aslı", ("whatsapp", "900001112233@s.whatsapp.net"))
    person(conn, "A.K.", ("whatsapp", "111@lid"))
    person(conn, "Aslı Kaya", ("iphone-photos", "U1"))
    person(conn, "Bora Tan", ("whatsapp", "222@lid"))
    person(conn, "Bora T", ("contacts", "G2"))
    with conn:
        put_attrs(conn, "contacts", [("contacts", "G1", "phone", "+900001112233"),
                                     ("contacts", "G1", "carddav", "C-1")])
        put_attrs(conn, "whatsapp", [("whatsapp", "111@lid", "phone", "+900001112233"),
                                     ("whatsapp", "222@lid", "abguid", "G2")])
        put_attrs(conn, "iphone-photos", [("iphone-photos", "U1", "carddav", "C-1")])
    res = kimlik.run(conn)
    m = methods(conn)
    assert m[(("whatsapp", "111@lid"), ("whatsapp", "900001112233@s.whatsapp.net"))] == "wa_lid_phone"
    assert m[(("contacts", "G1"), ("iphone-photos", "U1"))] == "photo_contact_uuid"
    assert m[(("contacts", "G2"), ("whatsapp", "222@lid"))] == "wa_contact_lid"
    u = uid(conn, "contacts", "G1")
    assert u and all(uid(conn, *k) == u for k in [
        ("phone", "+900001112233"), ("whatsapp", "900001112233@s.whatsapp.net"),
        ("whatsapp", "111@lid"), ("iphone-photos", "U1")])
    assert uid(conn, "whatsapp", "222@lid") == uid(conn, "contacts", "G2") != u
    assert res["lid_cozulmemis"] == 0 and res["cift_kayit_grup"] == 2
    p = kimlik.kimlik_path()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    saglik = json.loads((db.data_dir() / "processed/kimlik-saglik.json").read_text())
    assert saglik["lid"] == 2 and saglik["kisi_uid"] == 2


def test_shared_number_no_match(conn):
    person(conn, "Ev", ("contacts", "G1"))
    person(conn, "Ev 2", ("contacts", "G2"))
    person(conn, "x", ("whatsapp", "900001112233@s.whatsapp.net"))
    with conn:
        put_attrs(conn, "contacts", [("contacts", "G1", "phone", "+900001112233"),
                                     ("contacts", "G2", "phone", "+900001112233")])
    kimlik.run(conn)
    assert len({uid(conn, "contacts", "G1"), uid(conn, "contacts", "G2"),
                uid(conn, "whatsapp", "900001112233@s.whatsapp.net")}) == 3


def test_uid_stable_merge_and_split(conn):
    person(conn, "Can Er", ("whatsapp", "333@lid"))
    person(conn, "Can", ("whatsapp", "900002223344@s.whatsapp.net"))
    kimlik.run(conn)
    u_lid, u_pn = uid(conn, "whatsapp", "333@lid"), uid(conn, "whatsapp", "900002223344@s.whatsapp.net")
    assert u_lid != u_pn
    kimlik.run(conn)  # değişiklik yok → aynı uid'ler
    assert uid(conn, "whatsapp", "333@lid") == u_lid
    # LID'in numarası öğrenildi → iki kişi birleşir; eski uid'lerden biri kalır, öteki ona yönlenir
    with conn:
        put_attrs(conn, "whatsapp", [("whatsapp", "333@lid", "phone", "+900002223344")])
    res = kimlik.run(conn)
    merged = uid(conn, "whatsapp", "333@lid")
    assert merged in (u_lid, u_pn) and uid(conn, "whatsapp", "900002223344@s.whatsapp.net") == merged
    assert res["birlesen_uid"] == 1
    k = sqlite3.connect(kimlik.kimlik_path())
    other = ({u_lid, u_pn} - {merged}).pop()
    assert k.execute("SELECT merged_into FROM persons WHERE uid=?", (other,)).fetchone()[0] == merged
    assert k.execute("SELECT count(*) FROM link_log").fetchone()[0] == 3  # 2 ilk bağ + 1 taşınan
    # Tuna: aynı kişi değil (site kararı) → ayrılır; büyük parça uid'i korur, ayrılan yeni uid alır
    s = sqlite3.connect(os.environ["CFV_SITE_DECISIONS"])
    s.execute("CREATE TABLE decision (id INTEGER PRIMARY KEY, at TEXT, a_kind TEXT, a_alias TEXT, b_kind TEXT, "
              "b_alias TEXT, verdict TEXT, undone_at TEXT, note TEXT)")
    s.execute("INSERT INTO decision VALUES (1,'2026-12-09T00:00:00Z','whatsapp','333@lid','whatsapp',"
              "'900002223344@s.whatsapp.net','different',NULL,NULL)")
    s.commit()
    res = kimlik.run(conn)
    assert res["karar_gocu"] == 1
    a, b = uid(conn, "whatsapp", "333@lid"), uid(conn, "whatsapp", "900002223344@s.whatsapp.net")
    assert a != b and merged in (a, b)
    assert kimlik.run(conn)["karar_gocu"] == 0  # göç idempotent
    # site kararı geri aldı → göçte geri alma işareti taşınır, tekrar birleşir
    s.execute("UPDATE decision SET undone_at='2026-12-09T01:00:00Z' WHERE id=1")
    s.commit()
    kimlik.run(conn)
    assert uid(conn, "whatsapp", "333@lid") == uid(conn, "whatsapp", "900002223344@s.whatsapp.net")
    assert k.execute("SELECT count(*) FROM decision").fetchone()[0] == 1


def test_kendi_is_me(conn):
    person(conn, "Deniz Örnek", ("contacts", "G9"))
    person(conn, "DENIZ ÖRNEK", ("email", "deniz@example.com"))
    person(conn, "Deniz", ("whatsapp", "900009998877@s.whatsapp.net"))  # yalnız ilk isim: kendi değil
    kimlik.run(conn)
    u = uid(conn, "contacts", "G9")
    assert uid(conn, "email", "deniz@example.com") == u
    k = sqlite3.connect(kimlik.kimlik_path())
    assert k.execute("SELECT is_me FROM persons WHERE uid=?", (u,)).fetchone()[0] == 1
    assert k.execute("SELECT is_me FROM persons WHERE uid=?",
                     (uid(conn, "whatsapp", "900009998877@s.whatsapp.net"),)).fetchone()[0] == 0


# ------------------------------------------------------------------ kaynak okuyucuları

def _db(path, ddl, rows_sql=()):
    c = sqlite3.connect(path)
    c.executescript(ddl)
    for sql, rows in rows_sql:
        c.executemany(sql, rows)
    c.commit()
    c.close()


def test_whatsapp_lid_attrs(tmp_path):
    sh = tmp_path / "shared"
    sh.mkdir()
    _db(sh / "LID.sqlite", "CREATE TABLE ZWAZACCOUNT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER, ZPHONENUMBER);",
        [("INSERT INTO ZWAZACCOUNT (ZIDENTIFIER, ZPHONENUMBER) VALUES (?,?)",
          [("1@lid", "900001112233"), ("2@lid", None), ("3@lid", "12")])])
    _db(sh / "ContactsV2.sqlite",
        "CREATE TABLE ZWAADDRESSBOOKCONTACT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER, ZLID, ZWHATSAPPID, ZPHONENUMBER);",
        [("INSERT INTO ZWAADDRESSBOOKCONTACT (ZIDENTIFIER, ZLID, ZWHATSAPPID, ZPHONENUMBER) VALUES (?,?,?,?)",
          [("G1", "4@lid", "900004445566@s.whatsapp.net", "0 (555) 000"), ("G2", None, "5@lid", None),
           (None, "6@lid", None, None)])])
    kr = tmp_path / "lid-telefon.tsv"
    kr.write_text("lid\ttelefon\tad\n7\t+900007778899\tYedi\n9\t\t\nbozuk\n")
    rows, st = whatsapp.lid_attrs(sh, kr)
    got = {(r[1], r[2], r[3]) for r in rows}
    assert ("1@lid", "phone", "+900001112233") in got
    assert ("4@lid", "abguid", "G1") in got and ("4@lid", "phone", "+900004445566") in got
    assert ("5@lid", "abguid", "G2") in got
    assert ("7@lid", "phone", "+900007778899") in got   # köprü dışa aktarımı (lid '@lid'siz)
    assert not any(r[1] in ("2@lid", "3@lid", "6@lid", "9@lid") for r in rows)
    assert st == {"lid_phone_iphone": 1, "lid_phone_kopru": 1, "lid_abguid": 2}
    assert whatsapp.lid_attrs(tmp_path / "yok", tmp_path / "yok2") == ([], {
        "lid_phone_iphone": 0, "lid_phone_kopru": 0, "lid_abguid": 0})


def _keyed_archive(d: dict) -> bytes:
    objs = ["$null"]

    def add(x):
        if isinstance(x, dict):
            o = {"NS.keys": [], "NS.objects": [], "$class": None}
            objs.append(o)
            o["NS.keys"] = [add(k) for k in x]
            o["NS.objects"] = [add(v) for v in x.values()]
            return plistlib.UID(objs.index(o))
        if isinstance(x, list):
            o = {"NS.objects": [add(v) for v in x], "$class": None}
            objs.append(o)
            return plistlib.UID(len(objs) - 1)
        objs.append(x)
        return plistlib.UID(len(objs) - 1)

    root = add(d)
    for o in objs:
        if isinstance(o, dict):
            o["$class"] = plistlib.UID(0)
    return plistlib.dumps({"$version": 100000, "$archiver": "NSKeyedArchiver", "$top": {"root": root},
                           "$objects": objs}, fmt=plistlib.FMT_BINARY)


def test_photos_contact_dictionary():
    blob = _keyed_archive({"first-name": "Aslı", "phone-numbers": ["+90 000 111 22 33", "123"],
                           "carddav-uuids": ["C-1"], "email-addresses": ["Asli@Example.com"], "version": 1})
    assert photos.unarchive(blob)["carddav-uuids"] == ["C-1"]
    assert set(photos.contact_attrs(photos.unarchive(blob))) == {
        ("carddav", "C-1"), ("phone", "+900001112233"), ("email", "asli@example.com")}
    assert photos.unarchive(b"bozuk") is None and photos.contact_attrs(None) == []


# ------------------------------------------------------------------ adlar

def test_strip_tags_and_similarity():
    assert kimlik.strip_tags("Aslı Kaya NF") == "Aslı Kaya"
    assert kimlik.strip_tags("Can Er L R") == "Can Er"
    assert kimlik.strip_tags("Can L") == "Can"
    assert kimlik.strip_tags("ALİ VELİ") == "ALİ VELİ"        # tamamı büyük harf: dokunma
    assert kimlik.strip_tags("Aslı K.") == "Aslı K."           # noktalı baş harf kalır
    assert kimlik.name_tags("Aslı Kaya NF") == {"NF"}
    assert kimlik.jaro_winkler("martha", "marhta") == pytest.approx(0.961, abs=1e-3)
    assert kimlik.name_score("asli kaya", "asli kaya") == ("name_exact", 0.8)
    assert kimlik.name_score("asli kaya", "kaya asli")[0] == "name_exact"
    assert kimlik.name_score("mehmet yilmaz", "mehmet yilmz")[0] == "name_fuzzy"
    assert kimlik.name_score("ali hoca", "ali hoca okul")[1] < 0.7      # alt küme zayıf
    assert kimlik.name_score("asli kaya", "asli k")[0] == "name_prefix"
    assert kimlik.name_score("asli kaya", "bora tan") is None


def _ev(c, pid, day, kind="photo", payload=None, eid=None):
    c.execute("INSERT OR IGNORE INTO source (kind, raw_path, imported_at, importer) VALUES ('t','t','x','t')")
    sid = c.execute("SELECT id FROM source WHERE kind='t'").fetchone()[0]
    eid = c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, local_date, payload) "
                    "VALUES (?,?,?,?,?,?)", (sid, f"{kind}{day}{pid}{secrets_token()}", kind, day + "T10:00:00Z", day,
                                              json.dumps(payload) if payload else None)).lastrowid
    c.execute("INSERT INTO event_person VALUES (?,?,?,1.0)", (eid, pid, "sender" if kind == "whatsapp" else "in_photo"))
    return eid


def secrets_token():
    import secrets
    return secrets.token_hex(4)


def test_name_candidates_evidence_and_aday(conn):
    p1 = person(conn, "Aslı Kaya NF", ("contacts", "G1"))
    p2 = person(conn, "Aslı Kaya", ("whatsapp", "9@lid"))
    p3 = person(conn, "Yunus Emre TEK", ("contacts", "G3"))
    p4 = person(conn, "Yunus Emre İÜL R", ("whatsapp", "8@lid"))
    with conn:
        for d in range(1, 13):
            day = f"2026-11-{d:02d}"
            _ev(conn, p1, day)
            _ev(conn, p2, day, "whatsapp", {"chat_type": "group", "chat_jid": "g1@g.us"})
    kimlik.run(conn)
    ev = {((r[0], r[1]), (r[2], r[3])): (r[4], r[5], json.loads(r[6] or "{}"))
          for r in conn.execute("SELECT * FROM person_match")}
    m, conf, e = ev[(("contacts", "G1"), ("whatsapp", "9@lid"))]
    assert m == "name_exact" and e["ayni_gun"] == 12 and conf > 0.8
    m2, conf2, e2 = ev[(("contacts", "G3"), ("whatsapp", "8@lid"))]
    assert e2.get("farkli_etiket") and conf2 < 0.7
    k = sqlite3.connect(kimlik.kimlik_path())
    rows = k.execute("SELECT tur, a_alias, b_alias, etki, yontem, ozet FROM aday ORDER BY id").fetchall()
    assert ("alias", "G1", "9@lid") == rows[0][:3] and rows[0][3] == 24 and json.loads(rows[0][5])["ayni_gun"] == 12
    first_id = k.execute("SELECT id FROM aday WHERE a_alias='G1'").fetchone()[0]
    # site sözleşmesi: kisi / uye görünümleri
    assert k.execute("SELECT count(*) FROM kisi").fetchone()[0] == 4
    assert k.execute("SELECT count(*) FROM uye WHERE kind='contacts'").fetchone()[0] == 2
    # Tuna 'aynı' der (site kimlik API'si) → birleşir, aday listeden çıkar; geri alınca geri gelir (id korunmaz)
    did = kimlik.karar_yaz(("whatsapp", "9@lid"), ("contacts", "G1"), "same")
    kimlik.run(conn)
    assert uid(conn, "contacts", "G1") == uid(conn, "whatsapp", "9@lid")
    assert k.execute("SELECT count(*) FROM aday WHERE a_alias='G1'").fetchone()[0] == 0
    assert kimlik.geri_al(did) and not kimlik.geri_al(did)
    kimlik.run(conn)
    assert k.execute("SELECT count(*) FROM aday WHERE a_alias='G1'").fetchone()[0] == 1
    assert k.execute("SELECT count(*) FROM decision").fetchone()[0] == 1   # satır silinmez
    assert first_id


# ------------------------------------------------------------------ yüz kümeleri (cfv-photos)

def test_yuz_kumeleri(conn, tmp_path, monkeypatch):
    yd = tmp_path / "yuz"
    yd.mkdir()
    monkeypatch.setenv("CFV_YUZ", str(yd))
    person(conn, "Aslı Kaya", ("iphone-photos", "U1"))
    person(conn, "Bora Tan", ("contacts", "G2"))
    person(conn, "Cem", ("whatsapp", "900001112233@s.whatsapp.net"))
    kimlik.run(conn)
    u_bora = uid(conn, "contacts", "G2")
    rows = [
        {"kume": "k0001", "yuz_sayisi": 40, "ilk": "2024-03-02", "son": "2026-11-20", "kirpik": ["k0001/1.jpg"],
         "adaylar": [{"apple_person_uuid": "U1", "ad": "Aslı Kaya", "yontem": "apple-ad", "guven": 0.99},
                     {"uid": u_bora, "yontem": "whatsapp-dm", "guven": 0.1}]},   # bağlı kümede kuyruğa düşmez
        {"kume": "k0002", "yuz_sayisi": 7, "ilk": "2025-01-01", "son": "2025-02-01",
         "adaylar": [{"uid": u_bora, "ad": None, "yontem": "takvim", "guven": 0.97, "kanit": "aynı etkinlik 5 kez"}]},
        {"kume": "k0003", "yuz_sayisi": 3, "adaylar": []},
        {"kume": "k0004", "yuz_sayisi": 2, "adaylar": [{"wa_jid": "900001112233", "yontem": "whatsapp-gun",
                                                       "guven": 0.3}, {"cfv_person_id": 99999, "guven": 0.9}]},
        "bozuk",
    ]
    (yd / "kumeler.jsonl").write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    res = kimlik.run(conn)
    # Apple etiketi otomatik bağlar; takvim adayı onay bekler (≤0.85); adsız küme uid almaz
    assert uid(conn, "yuz", "k0001") == uid(conn, "iphone-photos", "U1")
    assert uid(conn, "yuz", "k0002") is None and uid(conn, "yuz", "k0003") is None
    assert res["yuz_kume"] == 4 and res["yuz_bagli"] == 1 and res["kisi_uid"] == 3
    k = sqlite3.connect(kimlik.kimlik_path())
    tur, a, b, etki, guven, yontem, oz = k.execute(
        "SELECT tur, a_alias, b_alias, etki, guven, yontem, ozet FROM aday WHERE tur='yuz' AND b_alias='k0002'").fetchone()
    assert (tur, a, b, etki, guven, yontem) == ("yuz", "G2", "k0002", kimlik.yuz_etki(7, 0), 0.85, "yuz_takvim")
    assert json.loads(oz) == {"kume": "k0002", "yuz_sayisi": 7, "ilk_ay": "2025-01", "son_ay": "2025-02"}
    # Tuna: aynı → küme o uid'e bağlanır, aday listeden düşer
    kimlik.karar_yaz(("contacts", "G2"), ("yuz", "k0002"), "same")
    kimlik.run(conn)
    assert uid(conn, "yuz", "k0002") == u_bora
    assert k.execute("SELECT b_alias, a_alias, yontem FROM aday WHERE tur='yuz'").fetchall() == [
        ("k0004", "900001112233@s.whatsapp.net", "yuz_whatsapp_gun")]   # cfv_person_id 99999 yok: atlandı


def test_yuz_ayni_aday_iki_kez(conn, tmp_path, monkeypatch):
    """cfv-photos aynı kümeye aynı uid'i aynı yöntemle iki kez önerebilir (iki ayrı DM kanıtı):
    person_match PK'si (a, b, method) tekil; güçlüsü kalır, diğerinin kanıtı korunur, sayı loglanır."""
    yd = tmp_path / "yuz"
    yd.mkdir()
    monkeypatch.setenv("CFV_YUZ", str(yd))
    person(conn, "Bora Tan", ("contacts", "G2"))
    person(conn, "Cem", ("whatsapp", "900001112233@s.whatsapp.net"))
    kimlik.run(conn)
    u = uid(conn, "contacts", "G2")
    rows = [{"kume": "k0009", "yuz_sayisi": 5, "adaylar": [
        {"uid": u, "yontem": "whatsapp-profil", "guven": 0.7},
        {"uid": u, "yontem": "whatsapp-dm", "guven": 0.2, "kanit": "dm A"},
        {"uid": u, "yontem": "whatsapp-dm", "guven": 0.4, "kanit": "dm B"},
        {"uid": u, "yontem": "Whatsapp DM", "guven": 0.1, "kanit": "dm C"}]}]
    (yd / "kumeler.jsonl").write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    res = kimlik.run(conn)
    assert res["yuz_cift_aday"] == 2
    got = conn.execute("SELECT method, confidence, evidence FROM person_match WHERE b_kind='yuz' "
                       "ORDER BY method").fetchall()
    assert [(m, c) for m, c, _ in got] == [("yuz_whatsapp_dm", 0.4), ("yuz_whatsapp_profil", 0.7)]
    assert json.loads(got[0][2]) == {"kanit": "dm B", "also_kanit": ["dm A", "dm C"]}


def test_instagram_aday(conn):
    p1 = person(conn, "Ece Ak", ("contacts", "G1"))
    p2 = person(conn, "Ece Ak", ("instagram", "ece.ak"))
    with conn:
        for d in (3, 4):
            _ev(conn, p2, f"2026-0{d}-01", "instagram")
    kimlik.run(conn)
    k = sqlite3.connect(kimlik.kimlik_path())
    tur, ak, aa, bk, ba, oz = k.execute("SELECT tur, a_kind, a_alias, b_kind, b_alias, ozet FROM aday").fetchone()
    assert (tur, ak, aa, bk, ba) == ("instagram", "contacts", "G1", "instagram", "ece.ak")
    assert json.loads(oz) == {"kullanici": "ece.ak", "gorunen_ad": "Ece Ak", "dm": 2,
                              "ilk_ay": "2026-03", "son_ay": "2026-04"}


def test_yuz_esleme(tmp_path):
    (tmp_path / "esleme.jsonl").write_text('{"eski":"k00001","yeni":"k00002"}\nbozuk\n{"eski":"k00002","yeni":"k00003"}\n')
    m = kimlik.yuz_esleme(tmp_path)
    assert m == {"k00001": "k00003", "k00002": "k00003"}
    eff = {kimlik._pair(("contacts", "G1"), ("yuz", "k00001")): {"id": 1, "verdict": "same", "at": "2026-12-01"}}
    assert list(kimlik.remap_yuz(eff, m)) == [kimlik._pair(("contacts", "G1"), ("yuz", "k00003"))]


def test_bozuk_wa_adi(conn):
    person(conn, "+EAA=", ("whatsapp", "11@lid"))
    person(conn, "+EAA=", ("whatsapp", "12@lid"))
    al = kimlik.load_aliases(conn)
    assert al[("whatsapp", "11@lid")].name == "11@lid" and al[("whatsapp", "11@lid")].norm != "eaa"
    kimlik.run(conn)
    k = sqlite3.connect(kimlik.kimlik_path())
    assert k.execute("SELECT count(*) FROM kisi").fetchone()[0] == 2           # ortak çöp ad birleştirmez
    assert k.execute("SELECT count(*) FROM aday").fetchone()[0] == 0


def test_yuz_etki_sirasi():
    assert kimlik.yuz_etki(40, 100) > kimlik.yuz_etki(2, 100) > 0   # aynı kişi: büyük küme önde
    assert kimlik.yuz_etki(3, 0) > 0


def test_yuz_kirpik_korunur(conn, tmp_path, monkeypatch):
    yd = tmp_path / "yuz"
    yd.mkdir()
    monkeypatch.setenv("CFV_YUZ", str(yd))
    person(conn, "Bora Tan", ("contacts", "G2"))
    kimlik.run(conn)
    u = uid(conn, "contacts", "G2")
    rec = {"kume": "k0009", "yuz_sayisi": 5, "adaylar": [{"uid": u, "yontem": "takvim", "guven": 0.3}]}
    (yd / "kumeler.jsonl").write_text(json.dumps(dict(rec, kirpik=["k0009/1.jpg"])) + "\n")
    kimlik.run(conn)
    (yd / "kumeler.jsonl").write_text(json.dumps(rec) + "\n")   # kirp.py henüz yazmadı
    kimlik.run(conn)
    k = sqlite3.connect(kimlik.kimlik_path())
    assert json.loads(k.execute("SELECT ozet FROM aday WHERE tur='yuz'").fetchone()[0])["kirpik"] == ["k0009/1.jpg"]
