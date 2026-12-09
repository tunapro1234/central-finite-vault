"""Instagram izleme/kaydetme kayıtları (Meta dışa aktarımı) → 'izleme' / 'kaydetme' olayları.

Okunan girdiler (zip açılmadan, başka bölüm okunmaz):
  ads_information/ads_and_topics/videos_watched.json      → izleme, tur=video   (reels/video)
  ads_information/ads_and_topics/posts_viewed.json        → izleme, tur=gonderi
  your_instagram_activity/story_interactions/stories_viewed.json → izleme, tur=hikaye
  your_instagram_activity/saved/saved_posts.json          → kaydetme, tur=gonderi
Yalnız zaman ve içeriğin sahibi hesap (Owner/Username) alınır; başlık, açıklama, link, etiket yazılmaz.
Meta bu dosyalarda yalnız son birkaç haftayı veriyor (kaydedilenler tüm zamanlar). Olay payload'ı:
{platform: instagram, tur, hesap}. Yeni dışa aktarım öncekinin olaylarının yerine geçer.
"""

from __future__ import annotations

import datetime as dt
import json
import zipfile
from collections import Counter
from pathlib import Path

from cfv.ingest import Batch, drop_other_snapshots, snapshot_date
from cfv.sources.instagram import fix, latest_export

IMPORTER = "cfv.sources.instagram_izleme@1"
KIND = "instagram-izleme"
FILES = {
    "ads_information/ads_and_topics/videos_watched.json": ("izleme", "video"),
    "ads_information/ads_and_topics/posts_viewed.json": ("izleme", "gonderi"),
    "your_instagram_activity/story_interactions/stories_viewed.json": ("izleme", "hikaye"),
    "your_instagram_activity/saved/saved_posts.json": ("kaydetme", "gonderi"),
}


def owner(rec: dict) -> str | None:
    """label_values içindeki Owner bölümünün Username'i."""
    for lv in rec.get("label_values") or []:
        if isinstance(lv, dict) and lv.get("title") == "Owner":
            for row in lv.get("dict") or []:
                for x in (row.get("dict") or [row]) if isinstance(row, dict) else []:
                    if isinstance(x, dict) and x.get("label") == "Username" and x.get("value"):
                        return fix(x["value"]).lower()
    return None


def ingest(conn, zpath: Path | None = None) -> dict:
    zpath = zpath or latest_export()
    if zpath is None or not zpath.exists():
        raise FileNotFoundError(zpath or "raw/instagram-*")
    batch = Batch(conn, KIND, zpath, IMPORTER, snapshot_date(zpath.parent.parent))
    stats: dict = {"eski_disaktarim_silinen": drop_other_snapshots(conn, KIND, batch.source_id)}
    seen: Counter = Counter()
    with zipfile.ZipFile(zpath) as z:
        names = {n.split("/", 1)[1] if n.split("/", 1)[0] not in ("ads_information", "your_instagram_activity")
                 and "/" in n else n: n for n in z.namelist()}   # bazı dökümlerde tek üst klasör olur
        for rel, (kind, tur) in FILES.items():
            name = names.get(rel)
            if not name:
                stats[f"{kind}_{tur}"] = None
                continue
            n = no_owner = 0
            first = last = None
            for rec in json.loads(z.read(name)):
                ts = rec.get("timestamp") if isinstance(rec, dict) else None
                if not isinstance(ts, (int, float)) or ts <= 0:
                    continue
                when = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
                hesap = owner(rec)
                no_owner += hesap is None
                base = f"{kind}/{tur}/{int(ts)}/{hesap}"
                seen[base] += 1
                batch.event(f"{base}#{seen[base]}", kind, when,
                            payload={"platform": "instagram", "tur": tur, "hesap": hesap})
                n += 1
                first = when if first is None or when < first else first
                last = when if last is None or when > last else last
            stats[f"{kind}_{tur}"] = {"n": n, "hesapsiz": no_owner, "ilk": first and first.date().isoformat(),
                                      "son": last and last.date().isoformat()}
    return stats
