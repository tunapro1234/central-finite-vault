"""WhatsApp (Business) ChatStorage.sqlite → 'whatsapp' event'leri (mesaj başına bir event).

Giden mesajlarda payload.yazan = tuna | agent:<ad> | bilinmiyor: sunucu agentları da Tuna'nın hesabından yazar;
stanza id köprü store'unun kopyasıyla (raw/whatsapp-kopru) eşlenir (cfv.sources.wa_yazan). Agent'ın yazdığında
ayrıca payload.agent=<ad>, sender=<ad>; DM karşı tarafı 'agent_counterpart' (kişi önemine girmesin).

Kimlik bilgisi (person_attr, eşleştirmeyi cfv.kimlik yapar):
  LID.sqlite ZWAZACCOUNT        '…@lid' → telefon ('phone' +E.164)  → kimlik yöntemi wa_lid_phone
  ContactsV2.sqlite             '…@lid' → rehber kaydı guid'i ('abguid') → wa_contact_lid
  processed/whatsapp-lid/lid-telefon.tsv   köprünün (1 Kas sonrası) LID→telefon dışa aktarımı (server-whatsapp,
                                           her gün 04:17; sütunlar lid, telefon (+E.164), ad; lid '@lid'siz)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from cfv import db
from cfv.ingest import Batch, drop_other_snapshots, iphone_extract, open_ro, put_attrs, snapshot_of
from cfv.ruya import is_dream_chat
from cfv.sources import wa_yazan
from cfv.timeutil import from_coredata

BOZUK_AD = re.compile(r"^\+[A-Za-z0-9+/]*={1,2}$")
IMPORTER = "cfv.sources.whatsapp@4"  # @2: giden mesajda yazan (tuna/agent/bilinmiyor); @3: LID kimlik bilgisi; @4: çöp ZFIRSTNAME
SHARED = ("AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared",)  # en yeni extract-<tarih>/ altında

SESSION_TYPE = {0: "dm", 1: "group", 2: "broadcast", 3: "status", 4: "community"}
MSG_TYPE = {0: "text", 1: "image", 2: "video", 3: "audio", 4: "contact", 5: "location",
            6: "system", 7: "link", 8: "document", 10: "call", 11: "gif", 14: "deleted",
            15: "sticker", 46: "poll"}
PLACEHOLDER = {"image": "[foto]", "video": "[video]", "audio": "[ses]", "contact": "[kişi kartı]",
               "location": "[konum]", "document": "[belge]", "sticker": "[çıkartma]",
               "gif": "[gif]", "deleted": "[silinmiş mesaj]", "call": "[arama]", "poll": "[anket]"}
SKIP_SESSIONS = {3}  # durum (status) güncellemeleri


def _pn(value: str | None) -> str | None:
    """'905551112233' / '905551112233@s.whatsapp.net' / '+90 555 …' → '+905551112233' (8–15 hane)."""
    if not value or not isinstance(value, str) or value.endswith(("@lid", "@g.us")):
        return None
    d = re.sub(r"\D", "", value.split("@", 1)[0])
    return "+" + d if 8 <= len(d) <= 15 and d[0] != "0" else None


def _open_opt(p: Path):
    try:
        return open_ro(p)
    except (FileNotFoundError, RuntimeError):
        return None


def lid_attrs(shared: Path, lid_tsv: Path | None = None) -> tuple[list[tuple], dict]:
    """LID takma adlarının telefon / rehber guid bilgisi → person_attr satırları + sayımlar."""
    rows: list[tuple] = []
    st = {"lid_phone_iphone": 0, "lid_phone_kopru": 0, "lid_abguid": 0}
    src = _open_opt(shared / "LID.sqlite")
    if src is not None:
        cols = {c[1] for c in src.execute("PRAGMA table_info(ZWAZACCOUNT)")}
        if {"ZIDENTIFIER", "ZPHONENUMBER"} <= cols:
            for r in src.execute("SELECT ZIDENTIFIER, ZPHONENUMBER FROM ZWAZACCOUNT "
                                 "WHERE ZIDENTIFIER LIKE '%@lid' AND ZPHONENUMBER IS NOT NULL"):
                n = _pn(r[1])
                if n:
                    rows.append(("whatsapp", r[0], "phone", n))
                    st["lid_phone_iphone"] += 1
    cv = _open_opt(shared / "ContactsV2.sqlite")
    if cv is not None:
        cols = {c[1] for c in cv.execute("PRAGMA table_info(ZWAADDRESSBOOKCONTACT)")}
        if {"ZIDENTIFIER", "ZLID", "ZWHATSAPPID"} <= cols:
            for r in cv.execute("SELECT ZIDENTIFIER, ZLID, ZWHATSAPPID, ZPHONENUMBER FROM ZWAADDRESSBOOKCONTACT "
                                "WHERE ZIDENTIFIER IS NOT NULL"):
                lids = {x for x in (r[1], r[2]) if x and x.endswith("@lid")}
                for lid in lids:
                    rows.append(("whatsapp", lid, "abguid", r[0]))
                    st["lid_abguid"] += 1
                    n = _pn(r[2]) or (_pn(r[3]) if (r[3] or "").startswith("+") else None)  # yerel biçim belirsiz
                    if n:
                        rows.append(("whatsapp", lid, "phone", n))
    lid_tsv = lid_tsv or db.data_dir() / "processed" / "whatsapp-lid" / "lid-telefon.tsv"
    if lid_tsv.is_file():
        for line in lid_tsv.read_text(encoding="utf-8").splitlines()[1:]:
            f = line.split("\t")
            if len(f) < 2 or not f[0].strip():
                continue
            lid = f[0].strip()
            lid = lid if lid.endswith("@lid") else lid + "@lid"
            n = _pn(f[1])
            if n and lid[:-4].isdigit():
                rows.append(("whatsapp", lid, "phone", n))
                st["lid_phone_kopru"] += 1
    return rows, st


def ingest(conn, shared: Path | None = None, kopru_raw: Path | None = None) -> dict:
    shared = shared or iphone_extract().joinpath(*SHARED)
    if kopru_raw is None:
        from cfv.sources.whatsapp_kopru import raw_dir
        kopru_raw = raw_dir()
    yazan_idx = wa_yazan.load(kopru_raw)
    db_path = shared / "ChatStorage.sqlite"
    src = open_ro(db_path)
    batch = Batch(conn, "whatsapp", db_path, IMPORTER, snapshot=snapshot_of(db_path))
    drop_other_snapshots(conn, "whatsapp", batch.source_id)
    stats = {"messages": 0, "skipped_system": 0, "chats": 0, "with_media": 0, "skipped_dream": 0,
             "yazan_tuna": 0, "yazan_agent": 0, "yazan_bilinmiyor": 0}

    sessions = {r["Z_PK"]: r for r in src.execute(
        "SELECT Z_PK, ZSESSIONTYPE, ZPARTNERNAME, ZCONTACTJID FROM ZWACHATSESSION")}
    members = {r["Z_PK"]: r for r in src.execute(
        "SELECT Z_PK, ZMEMBERJID, ZCONTACTNAME, ZFIRSTNAME FROM ZWAGROUPMEMBER")}
    pushnames = {r["ZJID"]: r["ZPUSHNAME"] for r in src.execute(
        "SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME")}
    stats["chats"] = sum(1 for s in sessions.values() if s["ZSESSIONTYPE"] not in SKIP_SESSIONS)

    def member_name(m):
        first = m["ZFIRSTNAME"]
        if first and BOZUK_AD.match(first):   # LID üyelerinde ad değil base64 ikili ("+EAA=", "+GAAgAA==")
            first = None
        return m["ZCONTACTNAME"] or first or pushnames.get(m["ZMEMBERJID"]) or m["ZMEMBERJID"]

    seen: set[str] = set()
    for r in src.execute("""
            SELECT m.Z_PK, m.ZSTANZAID, m.ZCHATSESSION, m.ZISFROMME, m.ZMESSAGETYPE, m.ZMESSAGEDATE,
                   m.ZTEXT, m.ZGROUPMEMBER, m.ZSTARRED, mi.ZMEDIALOCALPATH, mi.ZTITLE mtitle,
                   mi.ZLATITUDE, mi.ZLONGITUDE
            FROM ZWAMESSAGE m LEFT JOIN ZWAMEDIAITEM mi ON mi.Z_PK = m.ZMEDIAITEM
            ORDER BY m.ZMESSAGEDATE"""):
        s = sessions.get(r["ZCHATSESSION"])
        if s is None or s["ZSESSIONTYPE"] in SKIP_SESSIONS:
            continue
        if is_dream_chat(s["ZCONTACTJID"], s["ZPARTNERNAME"], s["ZSESSIONTYPE"] == 1):
            stats["skipped_dream"] += 1  # rüya grubu: metin yalnız dream tablosunda (cfv.ruya)
            continue
        mtype = MSG_TYPE.get(r["ZMESSAGETYPE"], f"type{r['ZMESSAGETYPE']}")
        text = r["ZTEXT"]
        if mtype == "system" and not text:
            stats["skipped_system"] += 1
            continue
        t = from_coredata(r["ZMESSAGEDATE"])
        if t is None:
            continue
        chat = s["ZPARTNERNAME"] or s["ZCONTACTJID"]
        ctype = SESSION_TYPE.get(s["ZSESSIONTYPE"], "other")
        from_me = bool(r["ZISFROMME"])
        sender_jid = sender = None
        if from_me:
            sender = "ben"
        elif ctype == "dm":
            sender_jid, sender = s["ZCONTACTJID"], chat
        elif r["ZGROUPMEMBER"] in members:
            mem = members[r["ZGROUPMEMBER"]]
            sender_jid, sender = mem["ZMEMBERJID"], member_name(mem)

        body = text or r["mtitle"] or PLACEHOLDER.get(mtype, f"[{mtype}]")
        if text and mtype not in ("text", "link"):
            body = f"{PLACEHOLDER.get(mtype, '')} {text}".strip()
        lat, lon = r["ZLATITUDE"], r["ZLONGITUDE"]
        if not lat and not lon:
            lat = lon = None
        ext = f"{s['ZCONTACTJID']}/{r['ZSTANZAID'] or r['Z_PK']}"
        if ext in seen:
            ext = f"{ext}#{r['Z_PK']}"
        seen.add(ext)
        payload = {"chat": chat, "chat_type": ctype, "chat_jid": s["ZCONTACTJID"],
                   "from_me": from_me, "sender": sender, "type": mtype,
                   "starred": bool(r["ZSTARRED"]) or None}
        agent = None
        if from_me:
            agent = wa_yazan.mark(payload, yazan_idx.yazan(r["ZSTANZAID"], t, text))
            stats["yazan_" + payload["yazan"].split(":")[0]] += 1
        eid = batch.event(ext, "whatsapp", t, title=chat, body=body, lat=lat, lon=lon, payload=payload)
        stats["messages"] += 1

        # karşı taraf: DM'de sohbet kişisi, grupta mesajı atan (agent'ın yazdığı DM kişi önemine girmesin)
        if ctype == "dm" and s["ZCONTACTJID"]:
            batch.link_person(eid, batch.person(s["ZCONTACTJID"], chat), "agent_counterpart" if agent else "counterpart")
        elif sender_jid:
            batch.link_person(eid, batch.person(sender_jid, sender), "sender")
        if r["ZMEDIALOCALPATH"]:
            p = shared / "Message" / r["ZMEDIALOCALPATH"]
            if p.exists():
                batch.media(eid, p, "attachment")
                stats["with_media"] += 1
    rows, st = lid_attrs(shared)
    stats.update(st)
    stats["attrs"] = put_attrs(conn, "whatsapp", rows)
    return stats
