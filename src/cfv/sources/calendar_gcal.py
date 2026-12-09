"""Google Takvim (gog API anlık görüntüsü) → 'calendar' event'leri.

Ham veri: data/raw/google-calendar/events.json (bkz. cfv.gcal_sync). Tekrarlayan olaylar
API tarafından açılmış gelir (her tekrar ayrı olay, `recurringEventId` ortak).
Resmî tatil takvimi ve CFV'nin kendi yazdığı etkinlikler (extendedProperties.private.cfv, ör. cfv.uyanis) atlanır.

payload: access_role = takvimin erişim rolü (owner/writer/reader/freeBusyReader; takvim listesinden),
transparency = opaque/transparent (API alanı yoksa varsayılanı opaque), event_type = default/
workingLocation/birthday/task/focusTime/outOfOffice/fromGmail (yoksa default). Tekrarlayan örnekler
API'den açılmış geldiği için alanlar örnek başına doğrudan okunur.

Silinen olaylar: gcal_sync her turda kaybolan olayların tam içeriğini `changes.jsonl`'a (`removed`)
yazar. Başlangıcı silinmenin fark edildiği andan (`at`) ÖNCE olanlar CFV'de kalır (geçmiş kaydı):
tag "silindi" + payload.silinme_at. Sonra başlayanlar (gerçekleşmemiş, iptal edilmiş planlar) alınmaz;
ham veride arşivli durur. Sonradan geri gelen (anlık görüntüde yeniden var olan) olay normal alınır.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from cfv import db
from cfv.ingest import Batch
from cfv.timeutil import DEFAULT_TZ

IMPORTER = "cfv.sources.calendar_gcal@3"
SKIP_CALENDAR_SUFFIX = ("#holiday@group.v.calendar.google.com",)


def default_path() -> Path:
    return db.data_dir() / "raw" / "google-calendar" / "events.json"


def _when(v: dict) -> tuple[dt.datetime, bool]:
    if v.get("dateTime"):
        return dt.datetime.fromisoformat(v["dateTime"]), False
    return dt.datetime.combine(dt.date.fromisoformat(v["date"]), dt.time(0), DEFAULT_TZ), True


def _key(e: dict) -> str:
    return f"{e['CalendarID']}/{e['id']}"


def _ours(e: dict) -> bool:
    """CFV'nin kendi yazdığı etkinlik (ör. cfv.uyanis: cfv=uyanis) → alınmaz, geri besleme olmasın."""
    return bool(((e.get("extendedProperties") or {}).get("private") or {}).get("cfv"))


def removed_past(changes: Path, present: set[str]) -> list[tuple[dict, str]]:
    """changes.jsonl → (olay, silinme_at): başlangıcı silinmeden önce olan, şu an anlık görüntüde
    olmayan silinmiş olaylar. Aynı olay birden çok kez silindiyse en son kayıt."""
    if not changes.exists():
        return []
    last: dict[str, tuple[dict, str]] = {}
    for line in changes.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        at = dt.datetime.fromisoformat(rec["at"].replace("Z", "+00:00"))
        for e in rec.get("removed") or []:
            if not e.get("start") or _key(e) in present:
                continue
            if _when(e["start"])[0] < at:
                last[_key(e)] = (e, rec["at"])
            else:
                last.pop(_key(e), None)  # en son silinmede gelecek tarihliydi → alınmaz
    return list(last.values())


def ingest(conn, path: Path | None = None) -> dict:
    path = path or default_path()
    if not path.exists():
        raise FileNotFoundError(path)
    snap = json.loads(path.read_text())
    names = {c["id"]: c.get("summary") or c["id"] for c in snap.get("calendars", [])}
    roles = {c["id"]: c.get("accessRole") for c in snap.get("calendars", [])}
    batch = Batch(conn, "calendar-google", path, IMPORTER, snapshot=snap.get("fetched_at"))
    stats = {"events": 0, "skipped": 0, "deleted_kept": 0}
    present = {_key(e) for e in snap["events"]}
    rows = [(e, None) for e in snap["events"]]
    rows += removed_past(path.parent / "changes.jsonl", present)
    for e, deleted_at in rows:
        cid = e["CalendarID"]
        if (cid.endswith(SKIP_CALENDAR_SUFFIX) or e.get("status") == "cancelled" or not e.get("start")
                or _ours(e)):
            stats["skipped"] += 1
            continue
        start, all_day = _when(e["start"])
        end = _when(e["end"])[0] if e.get("end") else None
        off = int(start.utcoffset().total_seconds() // 60)
        loc = e.get("location") or None
        attendees = [a["email"] for a in e.get("attendees") or [] if not a.get("self") and a.get("email")]
        payload = {"calendar": names.get(cid, cid), "account": "google", "all_day": all_day,
                   "location": loc, "attendees": attendees or None,
                   "event_type": e.get("eventType") or "default",
                   "access_role": roles.get(cid),
                   "transparency": e.get("transparency") or "opaque",
                   "recurring": e.get("recurringEventId"),
                   "url": e.get("htmlLink"), "created": e.get("created"),
                   "updated": e.get("updated")}
        if deleted_at:
            payload["silinme_at"] = deleted_at
        eid = batch.event(f"{cid}/{e['id']}", "calendar", start, end=end, tz_offset_min=off,
                    time_quality="day" if all_day else "exact",
                    title=e.get("summary") or None,
                    body="\n".join(x for x in (loc and f"Yer: {loc}", e.get("description")) if x) or None,
                    day=start.date().isoformat() if all_day else None,
                    payload=payload)
        if deleted_at:
            batch.tag(eid, "silindi")
            stats["deleted_kept"] += 1
        else:
            stats["events"] += 1
    return stats
