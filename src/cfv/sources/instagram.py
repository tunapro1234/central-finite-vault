"""Instagram DM'leri → 'instagram' olayları. İki kaynak, WhatsApp'taki iPhone + köprü ikilisi gibi:

  instagram        Meta "Bilgilerini indir" dışa aktarımı: raw/instagram-<tarih>/_zips/*.zip (en yeni tarih).
                   Zip SALT-OKUR, açılmadan okunur; yalnız your_instagram_activity/messages/<klasör>/<thread>/
                   message_N.json girdileri okunur (giriş/güvenlik ve diğer bölümler hiç açılmaz).
                   Meta metni UTF-8 baytlarını latin-1 kaçışlarıyla yazar ("Ã§") → `fix()` onarır.
  instagram-canli  server-instagram'ın canlı defterleri (/srv/instagram/veri: dm.jsonl, unsend.jsonl, edits.jsonl;
                   append-only). `topla` (gece turu, ingest'ten önce) yeni satırları raw/instagram-canli/<gün>.jsonl'e
                   EKLER (raw yalnız eklenir; aynı kayıt zaten raw'daysa atlanır). Ingest: dışa aktarımın tarihinden
                   ESKİ canlı mesajlar atlanır (dışa aktarım esas); yeni dışa aktarım gelince o mesajlar canli'dan
                   instagram'a geçer (azalma denetimi: akis.gunluk.HANDOVER).
                   Geri alınan mesaj (unsend) olayda kalır, payload.geri_alindi=true; düzenlenende body son metin,
                   payload.ilk_metin eski metin.

Olay: kind 'instagram', title = sohbet adı, payload {chat, chat_type dm|group, chat_id (thread id), klasor, from_me,
sender, type, kaynak disaktarim|canli}. Kişi alias'ı (source_kind 'instagram'):
  kullanıcı adı (küçük harf) biliniyorsa o; DM'de bilinmiyorsa 't:<thread_id>'; grupta yalnız görünen adı olan
  gönderen 'ad:<görünen ad>'. Kullanıcı adı bilinen DM kişisine 't:<thread_id>' ek alias olarak da bağlanır.
Dışa aktarım klasör adının sonundaki sayı canlı thread_id ile aynıdır (eşleme bunun üstüne kurulu).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import zipfile
from collections import Counter
from pathlib import Path

from cfv import db
from cfv.ingest import Batch, drop_other_snapshots, snapshot_date

IMPORTER = "cfv.sources.instagram@1"
KIND = "instagram"
LIVE_KIND = "instagram-canli"
LIVE_DIR = Path(os.environ.get("CFV_IG_VERI", "/srv/instagram/veri"))
LEDGERS = ("dm.jsonl", "unsend.jsonl", "edits.jsonl")
MSG_PATH = re.compile(r"(?:^|/)messages/(inbox|message_requests|archived_threads|filtered_threads)/"
                      r"([^/]+)/message_\d+\.json$")
MEDIA = (("photos", "foto"), ("videos", "video"), ("audio_files", "ses"), ("gifs", "gif"), ("files", "dosya"))
LIVE_TYPE = {"text": "text", "media": "foto", "photo": "foto", "image": "foto", "video": "video", "voice": "ses",
             "voice_media": "ses", "audio": "ses", "link": "link", "clip": "reel", "reel": "reel", "share": "link",
             "story_share": "hikaye", "like": "begeni"}
UTC = dt.timezone.utc


def fix(s):
    """Meta'nın latin-1 kaçışlı UTF-8'i → düzgün metin (zaten düzgünse dokunmaz). Sözlük/liste içine de iner."""
    if isinstance(s, str):
        try:
            return s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return s
    if isinstance(s, list):
        return [fix(x) for x in s]
    if isinstance(s, dict):
        return {k: fix(v) for k, v in s.items()}
    return s


def live_raw_dir() -> Path:
    return db.data_dir() / "raw" / LIVE_KIND


def state_path() -> Path:
    return db.data_dir() / "processed" / LIVE_KIND / "okuma.json"


def latest_export(root: Path | None = None) -> Path | None:
    """raw/instagram-<tarih>/_zips/*.zip içinden en yeni tarihli klasörün en yeni zip'i."""
    root = root or db.data_dir() / "raw"
    dirs = sorted((d for d in root.glob("instagram-2*") if d.is_dir() and any((d / "_zips").glob("*.zip"))),
                  key=lambda d: d.name)
    return sorted((dirs[-1] / "_zips").glob("*.zip"))[-1] if dirs else None


# ---- 1. topla (canlı defterler → raw) --------------------------------------------------------------------------
def _key(rec: dict, line: str) -> str:
    o, iid = rec.get("olay"), rec.get("item_id")
    if o == "yeni" and iid:
        return f"yeni:{iid}"
    if o == "geri_al" and iid:
        return f"geri_al:{iid}"
    if o == "duzenle" and iid:
        return f"duzenle:{iid}:" + hashlib.sha1((rec.get("yeni_metin") or "").encode()).hexdigest()[:12]
    return "sha1:" + hashlib.sha1(line.encode()).hexdigest()


def _raw_lines(d: Path):
    for f in sorted(d.glob("*.jsonl")):
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line:
                    yield line


def collect(src: Path | None = None, out: Path | None = None, *, today: dt.date | None = None,
            dry_run: bool = False) -> dict:
    """Canlı defterlerin yeni satırlarını raw'a ekle (inode+offset ile artımlı). dry_run: yalnız say."""
    src, out = src or LIVE_DIR, out or live_raw_dir()
    today = today or dt.date.today()
    st_path = state_path() if out == live_raw_dir() else out.parent / f".{out.name}-okuma.json"
    pos = json.loads(st_path.read_text()) if st_path.exists() else {}
    seen = set()
    for line in _raw_lines(out):
        try:
            seen.add(_key(json.loads(line), line))
        except ValueError:
            continue
    stats = {"okunan": 0, "yeni": 0, "zaten_var": 0, "bozuk": 0}
    new_lines: list[str] = []
    new_pos = dict(pos)
    for name in LEDGERS:
        f = src / name
        if not f.is_file():
            continue
        st, old = f.stat(), pos.get(name, {})
        off = old.get("offset", 0) if old.get("inode") == st.st_ino and old.get("offset", 0) <= st.st_size else 0
        with f.open("rb") as fh:
            fh.seek(off)
            chunk = fh.read()
        done = chunk.rfind(b"\n") + 1                           # yarım yazılmış son satır sonraki tura
        new_pos[name] = {"inode": st.st_ino, "offset": off + done}
        for line in chunk[:done].decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            stats["okunan"] += 1
            try:
                rec = json.loads(line)
            except ValueError:
                stats["bozuk"] += 1
                continue
            k = _key(rec, line)
            if k in seen:
                stats["zaten_var"] += 1
                continue
            seen.add(k)
            new_lines.append(line)
    stats["yeni"] = len(new_lines)
    if dry_run:
        return stats
    if new_lines:
        out.mkdir(parents=True, exist_ok=True)
        target = out / f"{today.isoformat()}.jsonl"
        with target.open("a", encoding="utf-8") as fh:            # yalnız ekleme
            fh.write("".join(line + "\n" for line in new_lines))
            fh.flush()
            os.fsync(fh.fileno())
        stats["dosya"] = target.name
    st_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = st_path.with_name(st_path.name + ".yeni")
    tmp.write_text(json.dumps(new_pos))
    tmp.replace(st_path)
    return stats


# ---- 2. okuma ------------------------------------------------------------------------------------------------
def read_export(zpath: Path) -> list[dict]:
    """Zip'teki sohbetler: [{thread_id, klasor, title, participants, messages}] (metinler onarılmış)."""
    threads: dict[str, dict] = {}
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            m = MSG_PATH.search(name)
            if not m:
                continue
            klasor, folder = m.groups()
            d = json.loads(z.read(name))
            tid = folder.rsplit("_", 1)[-1]
            t = threads.setdefault(folder, {"thread_id": tid, "folder": folder, "klasor": klasor,
                                            "title": fix(d.get("title")) or folder,
                                            "participants": [fix(p.get("name")) for p in d.get("participants", [])
                                                             if isinstance(p, dict)],
                                            "messages": []})
            t["messages"].extend(d.get("messages", []))
    return list(threads.values())


def owner_name(threads: list[dict]) -> str | None:
    """Hesap sahibinin görünen adı: neredeyse her sohbette katılımcı olan ad."""
    c = Counter(p for t in threads for p in set(t["participants"]))
    if not c:
        return None
    name, n = c.most_common(1)[0]
    return name if n >= max(2, len(threads) * 0.8) else None


def _export_body(m: dict) -> tuple[str, str, dict]:
    """(body, type, ek) — ek: link/paylaşım, tepkiler, medya adları (yalnız dosya adı)."""
    ek: dict = {}
    text = fix(m.get("content")) or ""
    typ = "text" if text else "diger"
    for key, t in MEDIA:
        if m.get(key):
            ek[key] = [Path(x.get("uri", "")).name for x in m[key] if isinstance(x, dict)]
            typ = t
            break
    if m.get("share"):
        sh = fix(m["share"])
        ek["share"] = {k: v for k, v in sh.items() if isinstance(v, str)}
        typ = "link" if typ in ("text", "diger") else typ
    if m.get("reactions"):
        ek["reactions"] = [{"r": fix(r.get("reaction")), "kim": fix(r.get("actor"))} for r in m["reactions"]
                           if isinstance(r, dict)]
    if "call_duration" in m:
        ek["call_duration"] = m["call_duration"]
        typ = "arama"
    body = text
    if typ in {t for _, t in MEDIA} and not text:
        body = f"[{typ}]"
    elif typ == "link" and not text:
        body = ek["share"].get("link") or "[paylaşım]"
    elif typ == "arama" and not text:
        body = "[arama]"
    elif typ == "diger":
        body = "[içerik yok]"      # süresi dolan medya, çıkartma, silinmiş paylaşım: dışa aktarım içeriği vermiyor
    return body, typ, ek


def read_live(raw: Path) -> tuple[dict, dict, dict, dict]:
    """raw/instagram-canli → (mesajlar{item_id: rec}, geri_al{item_id: rec}, duzenle{item_id: [rec..]},
    thread{thread_id: {baslik, grup, kisiler}})."""
    msgs, unsent, edits, threads = {}, {}, {}, {}
    if not raw.is_dir():
        return msgs, unsent, edits, threads
    for line in _raw_lines(raw):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        o, iid = r.get("olay"), r.get("item_id")
        if r.get("thread"):
            threads[str(r.get("thread_id"))] = r["thread"]
        if not iid:
            continue
        if o == "yeni":
            msgs.setdefault(iid, r)
        elif o == "geri_al":
            unsent[iid] = r
        elif o == "duzenle":
            edits.setdefault(iid, []).append(r)
    return msgs, unsent, edits, threads


def _live_type(t: str | None) -> str:
    t = (t or "text").lower()
    if t in LIVE_TYPE:
        return LIVE_TYPE[t]
    if "share" in t or t.endswith("_xma"):
        return "link"
    if "reaction" in t:
        return "tepki"
    return "sistem" if "reachability" in t or t.endswith("_xmat") else "diger"


def _ms(ts) -> dt.datetime:
    ts = int(ts)
    ts = ts // 1000 if ts > 10**14 else ts        # µs → ms
    return dt.datetime.fromtimestamp(ts / 1000, UTC)


class _People:
    """Alias çözümü (sözleşme modül başında). DM thread'i → kullanıcı adı (canlıdan), ad → alias (DM başlıkları)."""

    def __init__(self, batch: Batch, threads_live: dict, export_threads: list[dict], owner: str | None):
        self.b, self.owner = batch, owner
        self.user_of_thread = {tid: k[0].lower() for tid, t in threads_live.items()
                               if not t.get("grup") and (k := t.get("kisiler")) and len(k) == 1}
        names: dict[str, set] = {}
        for t in export_threads:
            others = [p for p in t["participants"] if p != owner]
            if len(t["participants"]) <= 2 and len(others) == 1:
                names.setdefault(others[0], set()).add(self.dm_alias(t["thread_id"]))
        for tid, t in threads_live.items():
            if tid in self.user_of_thread and t.get("baslik"):
                names.setdefault(t["baslik"], set()).add(self.user_of_thread[tid])
        self.alias_of_name = {n: next(iter(a)) for n, a in names.items() if len(a) == 1}

    def dm_alias(self, tid: str) -> str:
        return self.user_of_thread.get(tid) or f"t:{tid}"

    def dm(self, tid: str, name: str) -> int:
        alias, t_alias = self.dm_alias(tid), f"t:{tid}"
        if alias == t_alias:
            return self.b.person(alias, name, KIND)
        # kullanıcı adı sonradan öğrenildiyse önceki 't:<thread>' kişisi korunur, kullanıcı adı ona eklenir
        q = "SELECT person_id FROM person_alias WHERE source_kind=? AND alias=?"
        c = self.b.conn
        if not c.execute(q, (KIND, alias)).fetchone() and (row := c.execute(q, (KIND, t_alias)).fetchone()):
            self.b.conn.execute("INSERT INTO person_alias (person_id, source_kind, alias, name) VALUES (?,?,?,?)",
                                (row[0], KIND, alias, name))
        pid = self.b.person(alias, name, KIND)
        self.b.conn.execute("INSERT OR IGNORE INTO person_alias (person_id, source_kind, alias, name) "
                            "VALUES (?,?,?,?)", (pid, KIND, t_alias, name))
        return pid

    def sender(self, name: str | None, username: str | None) -> int | None:
        if username:
            return self.b.person(username.lower(), name or username, KIND)
        if not name:
            return None
        return self.b.person(self.alias_of_name.get(name) or f"ad:{name}", name, KIND)


# ---- 3. ingest -----------------------------------------------------------------------------------------------
def ingest(conn, zpath: Path | None = None) -> dict:
    """Dışa aktarım → kaynak 'instagram'. Canlı kaynak ayrıca `ingest_live` (SOURCES'ta instagram-canli)."""
    zpath = zpath or latest_export()
    if zpath is None or not zpath.exists():
        raise FileNotFoundError(zpath or db.data_dir() / "raw" / "instagram-*")
    threads = read_export(zpath)
    owner = owner_name(threads)
    _, _, _, live_threads = read_live(live_raw_dir())
    batch = Batch(conn, KIND, zpath, IMPORTER, snapshot_date(zpath.parent.parent))
    people = _People(batch, live_threads, threads, owner)
    dropped = drop_other_snapshots(conn, KIND, batch.source_id)   # eski dışa aktarım olayları (yenisi hepsini getirir)
    stats = {"sohbet": len(threads), "mesaj": 0, "grup": 0, "istek": 0, "giden": 0, "geri_alinan": 0,
             "bozuk": 0, "sahip_bulundu": owner is not None, "eski_disaktarim_silinen": dropped}
    last = None
    for t in threads:
        tid, group = t["thread_id"], len(t["participants"]) > 2
        ctype = "group" if group else "dm"
        title = t["title"]
        dm_pid = None if group else people.dm(tid, title)
        seen: Counter = Counter()
        for m in t["messages"]:
            try:
                when = _ms(m["timestamp_ms"])
            except (KeyError, TypeError, ValueError):
                stats["bozuk"] += 1
                continue
            sender = fix(m.get("sender_name"))
            from_me = owner is not None and sender == owner
            body, typ, ek = _export_body(m)
            base = json.dumps([m.get("timestamp_ms"), sender, body, typ], ensure_ascii=False)
            seen[base] += 1                                    # aynı ms'de aynı içerik: sırayla ayrılır
            k = hashlib.sha1(f"{base}#{seen[base]}".encode()).hexdigest()[:16]
            payload = {"chat": title, "chat_type": ctype, "chat_id": tid, "klasor": t["klasor"], "from_me": from_me,
                       "sender": "ben" if from_me else sender, "type": typ, "kaynak": "disaktarim", **ek}
            if m.get("is_unsent") or m.get("is_unsent_image_by_messenger_kid_parent"):
                payload["geri_alindi"] = True
                stats["geri_alinan"] += 1
            eid = batch.event(f"{tid}/{k}", "instagram", when, title=title, body=body, payload=payload)
            stats["mesaj"] += 1
            stats["giden"] += from_me
            stats["grup"] += group
            stats["istek"] += t["klasor"] == "message_requests"
            last = when if last is None or when > last else last
            if from_me:
                continue
            if dm_pid is not None:
                batch.link_person(eid, dm_pid, "counterpart")
            elif (pid := people.sender(sender, None)) is not None:
                batch.link_person(eid, pid, "sender")
    stats["kisi_alias"] = conn.execute("SELECT count(*) FROM person_alias WHERE source_kind=?", (KIND,)).fetchone()[0]
    stats["son"] = last.isoformat() if last else None
    return stats


def ingest_live(conn, raw: Path | None = None) -> dict:
    raw = raw or live_raw_dir()
    if not raw.is_dir() or not any(raw.glob("*.jsonl")):
        raise FileNotFoundError(raw)
    msgs, unsent, edits, threads = read_live(raw)
    zpath = latest_export()
    cut = (dt.datetime.fromisoformat(snapshot_date(zpath.parent.parent)).replace(tzinfo=UTC) if zpath else None)
    batch = Batch(conn, LIVE_KIND, raw, IMPORTER)
    people = _People(batch, threads, [], None)
    stats = {"satir_mesaj": len(msgs), "mesaj": 0, "disaktarimdan_eski": 0, "geri_alinan": 0, "duzenlenen": 0,
             "bozuk": 0, "yalniz_geri_al": 0}
    # yalnız unsend defterinde olan (dm.jsonl'e girmeden geri alınan) mesajlar da olay olsun
    for iid, u in unsent.items():
        if iid not in msgs and u.get("mesaj_ts"):
            msgs[iid] = {"thread_id": u.get("thread_id"), "item_id": iid, "ts": u["mesaj_ts"],
                         "gonderen": u.get("gonderen"), "metin": u.get("metin"), "tur": u.get("tur") or "text"}
            stats["yalniz_geri_al"] += 1
    last = None
    for iid, r in msgs.items():
        try:
            when = _ms(r["ts"])
        except (KeyError, TypeError, ValueError):
            stats["bozuk"] += 1
            continue
        if cut and when < cut:
            stats["disaktarimdan_eski"] += 1
            continue
        tid = str(r.get("thread_id"))
        th = threads.get(tid) or r.get("thread") or {}
        group = bool(th.get("grup"))
        title = th.get("baslik") or tid
        from_me = r.get("gonderen") == "ben"
        typ = _live_type(r.get("tur"))
        text = r.get("metin")
        body = text if text else f"[{typ}]"
        payload = {"chat": title, "chat_type": "group" if group else "dm", "chat_id": tid,
                   "klasor": (th.get("klasor") or "").lower() or None, "from_me": from_me,
                   "sender": "ben" if from_me else r.get("gonderen"), "type": typ, "kaynak": "canli"}
        if r.get("ek"):
            payload["ek"] = r["ek"]
        if iid in edits:
            e = sorted(edits[iid], key=lambda x: x.get("zaman") or 0)
            payload["ilk_metin"] = e[0].get("eski_metin")
            body = e[-1].get("yeni_metin") or body
            stats["duzenlenen"] += 1
        if iid in unsent:
            payload["geri_alindi"] = True
            stats["geri_alinan"] += 1
        eid = batch.event(f"{tid}/{iid}", "instagram", when, title=title, body=body, payload=payload)
        stats["mesaj"] += 1
        last = when if last is None or when > last else last
        if from_me:
            continue
        if not group:
            batch.link_person(eid, people.dm(tid, title), "counterpart")
        elif (pid := people.sender(None, r.get("gonderen"))) is not None:
            batch.link_person(eid, pid, "sender")
    if last:
        conn.execute("UPDATE source SET snapshot=? WHERE id=?",
                     (last.strftime("%Y-%m-%dT%H:%M:%SZ"), batch.source_id))
    stats["disaktarim_kesim"] = cut.date().isoformat() if cut else None
    return stats


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] != ["topla"]:
        sys.exit("kullanım: python -m cfv.sources.instagram topla [--dry-run]")
    print(json.dumps(collect(dry_run="--dry-run" in sys.argv), ensure_ascii=False))
