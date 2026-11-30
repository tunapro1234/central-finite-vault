"""Worktrack (laptop PC kullanımı) ham kopyaları (raw/worktrack/<tarih>/<host>/, cfv.worktrack_cek) → zaman çizelgesi.

Kaynak satırı (activity.jsonl): odaktaki pencere {start, end, dur, class, title, ws, work, block}, unix saniye.
`class=""` (odak yok: kilit/uyku) ve `__idle__` (boşta) satırları kullanım sayılmaz, oturumları böler.
Tüm .tamam'lı kopyalar birleştirilir; satır kimliği (host, start ms). Aynı anahtar birden çok kopyada farklı
içerikle gelirse (laptop satırı düzeltmiş) en yeni kopya kazanır ve `degisen` sayılır → kopya olay yok.

Olaylar (external_id yalnız başlangıca bağlı: yeni veri gelince son olay yalnız uzar):
  pc_session  aktif satırlar arası boşluk ≤ 5 dk ise tek oturum        <host>:oturum:<start ms>
  pc_app      aynı uygulamada ardışık odak (arada ≤ 60 sn boşta/odak-yok) <host>:app:<start ms>
  work_block  F9/F10 work-mode bloğu (events.jsonl)                      <host>:blok:<block>
  reading     okuma modu oturumu (events.jsonl)                          <host>:okuma:<session>
pc_app.body = en uzun pencere başlıkları (yalnız özel DB'nin FTS'i için; site/rapor ham başlık göstermez).
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from pathlib import Path

from cfv.ingest import Batch
from cfv.timeutil import DEFAULT_TZ, from_unix
from cfv.worktrack_cek import SMALL, activity_key, line_id, parse_line, partial_dirs, raw_dir, read_gz_lines, snapshots

IMPORTER = "cfv.sources.worktrack@1"
KIND = "worktrack"
INACTIVE = ("", "__idle__")
SESSION_GAP = 300.0
APP_GAP = 60.0
LONG_ROW = 3600.0
TOP_TITLES = 5
BLOCK_END = ("complete", "abort", "cancel")
RESULT = {"complete": "tamam", "abort": "yarida", "cancel": "iptal", "reopen": "acik", "start": "acik",
          "resume": "acik", "pause": "duraklatildi"}


def is_active(r: dict) -> bool:
    return (r.get("class") or "") not in INACTIVE


# ---- ham veri ----------------------------------------------------------------------------------------------

def load(root: Path | None = None) -> dict:
    """{'hostlar': {host: {'rows': [...], 'events': [...]}}, 'stats': {...}} — satırlar start sırasında."""
    root = root or raw_dir()
    if not root.is_dir():
        raise FileNotFoundError(root)
    snaps = snapshots(root)
    rows: dict[str, dict[int, dict]] = defaultdict(dict)
    ev_lines: dict[str, dict[tuple, dict]] = defaultdict(dict)
    bad_ids: set[str] = set()
    changed = 0
    for snap in snaps:
        for hd in sorted(p for p in snap.iterdir() if p.is_dir()):
            host = hd.name
            for p in sorted(hd.glob("activity*.jsonl.gz")):
                for line in read_gz_lines(p):
                    rec = parse_line(line)
                    k = activity_key(rec) if rec else None
                    if k is None:
                        bad_ids.add(line_id(line))
                        continue
                    old = rows[host].get(k)
                    if old is not None and old != rec:
                        changed += 1
                    rows[host][k] = rec
            ep = hd / (SMALL[0] + ".gz")
            if ep.exists():
                for line in read_gz_lines(ep):
                    rec = parse_line(line)
                    if rec and "ts" in rec and "event" in rec:
                        # events.jsonl her değiştiğinde tam kopyalanır: aynı olay birçok kopyada → anahtarla tek
                        ev_lines[host][(rec["ts"], rec["event"], rec.get("block"), rec.get("session"))] = rec
    out = {}
    for host in sorted(set(rows) | set(ev_lines)):
        rs = [dict(r, _k=k) for k, r in sorted(rows[host].items())]
        evs = sorted(ev_lines[host].values(), key=lambda e: (e["ts"], e.get("event")))
        out[host] = {"rows": rs, "events": evs}
    return {"hostlar": out, "stats": {"klasor": len(snaps), "yarim_klasor": len(partial_dirs(root)),
                                      "satir": sum(len(v) for v in rows.values()), "bozuk": len(bad_ids),
                                      "degisen": changed},
            "snapshot": snaps[-1].name[:10] if snaps else None}


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def row_span(r: dict) -> tuple[float, float]:
    s = _f(r.get("start"))
    e = _f(r.get("end"), s + _f(r.get("dur")))
    return s, max(s, e)


# ---- birleştirme -------------------------------------------------------------------------------------------

def sessions(rows: list[dict], gap: float = SESSION_GAP) -> list[list[dict]]:
    """Aktif satır grupları: ardışık aktif satırlar arası boşluk ≤ gap."""
    out: list[list[dict]] = []
    end = None
    for r in rows:
        if not is_active(r):
            continue
        s, e = row_span(r)
        if out and end is not None and s - end <= gap:
            out[-1].append(r)
            end = max(end, e)
        else:
            out.append([r])
            end = e
    return out


def app_runs(rows: list[dict], gap: float = APP_GAP) -> list[list[dict]]:
    """Aynı class'ta ardışık odak; arada başka uygulama yoksa ve boşluk (boşta/odak-yok dahil) ≤ gap ise birleşir."""
    out: list[list[dict]] = []
    end = None
    cls = None
    for r in rows:
        s, e = row_span(r)
        if not is_active(r):
            if end is not None and e - end > gap:  # uzun boşta: koşu kapanır
                cls = None
            continue
        c = r.get("class")
        if out and c == cls and end is not None and s - end <= gap:
            out[-1].append(r)
            end = max(end, e)
        else:
            out.append([r])
            cls, end = c, e
    return out


def _secs(rs: list[dict]) -> float:
    return sum(row_span(r)[1] - row_span(r)[0] for r in rs)


def _off(t: dt.datetime) -> int:
    return int(t.astimezone(DEFAULT_TZ).utcoffset().total_seconds() // 60)


def block_summaries(events: list[dict]) -> tuple[list[dict], list[dict]]:
    """events.jsonl → (work-mode blokları, okuma oturumları)."""
    blocks: dict[int, list[dict]] = defaultdict(list)
    reads: dict[int, list[dict]] = defaultdict(list)
    for e in events:
        if "block" in e:
            blocks[e["block"]].append(e)
        elif "session" in e:
            reads[e["session"]].append(e)
    bl = []
    for bid, es in sorted(blocks.items()):
        es = sorted(es, key=lambda e: e["ts"])
        starts = [e for e in es if e["event"] == "start"]
        t0 = starts[0]["ts"] if starts else bid
        state, end, elapsed = "acik", None, None
        pauses = 0
        for e in es:
            ev = e["event"]
            if ev == "pause":
                pauses += 1
            if ev in BLOCK_END:
                end = e["ts"]
                if "elapsed" in e:
                    elapsed = e["elapsed"]
            elif ev == "reopen":
                end = None
            state = RESULT.get(ev, state)
        first = starts[0] if starts else es[0]
        bl.append({"block": bid, "start": t0, "end": end, "sonuc": state, "plan_sn": first.get("duration"),
                   "agirlik": first.get("weight"), "gecen_sn": elapsed, "duraklatma": pauses,
                   "olaylar": [e["event"] for e in es]})
    rd = []
    for sid, es in sorted(reads.items()):
        es = sorted(es, key=lambda e: e["ts"])
        stop = [e for e in es if e["event"] == "reading_stop"]
        rd.append({"session": sid, "start": sid, "end": stop[-1]["ts"] if stop else None,
                   "gecen_sn": stop[-1].get("elapsed") if stop else None})
    return bl, rd


# ---- ingest ------------------------------------------------------------------------------------------------

def ingest(conn, root: Path | None = None) -> dict:
    root = root or raw_dir()
    data = load(root)
    if not data["hostlar"]:
        raise FileNotFoundError(f"{root}: .tamam'lı kopya yok")
    b = Batch(conn, KIND, root, IMPORTER, snapshot=data["snapshot"])
    st = dict(data["stats"])
    cnt = Counter()
    for host, hv in data["hostlar"].items():
        rows = hv["rows"]
        for grp in sessions(rows):
            s, e = row_span(grp[0])[0], max(row_span(r)[1] for r in grp)
            apps = Counter()
            for r in grp:
                apps[r.get("class")] += row_span(r)[1] - row_span(r)[0]
            active = sum(apps.values())
            switches = sum(1 for a, c in zip(grp, grp[1:]) if a.get("class") != c.get("class"))
            work = sum(row_span(r)[1] - row_span(r)[0] for r in grp if r.get("work"))
            top = [a for a, _ in apps.most_common(2)]
            start = from_unix(s)
            b.event(f"{host}:oturum:{grp[0]['_k']}", "pc_session", start, end=from_unix(e), tz_offset_min=_off(start),
                    title="PC: " + ", ".join(top),
                    payload={"host": host, "aktif_sn": round(active), "bosluk_sn": round(e - s - active),
                             "gecis": switches, "is_sn": round(work),
                             "uygulama": {a: round(v) for a, v in apps.most_common()}})
            cnt["pc_session"] += 1
        for grp in app_runs(rows):
            s, e = row_span(grp[0])[0], max(row_span(r)[1] for r in grp)
            titles = Counter()
            for r in grp:
                if r.get("title"):
                    titles[r["title"]] += row_span(r)[1] - row_span(r)[0]
            top = titles.most_common(TOP_TITLES)
            start = from_unix(s)
            blocks = sorted({r["block"] for r in grp if r.get("block") is not None})
            b.event(f"{host}:app:{grp[0]['_k']}", "pc_app", start, end=from_unix(e), tz_offset_min=_off(start),
                    title=grp[0].get("class"), body="\n".join(t for t, _ in top) or None,
                    payload={"host": host, "aktif_sn": round(_secs(grp)), "odak": len(grp),
                             "ws": sorted({str(r.get("ws")) for r in grp if r.get("ws") is not None}),
                             "is_sn": round(_secs([r for r in grp if r.get("work")])), "bloklar": blocks,
                             "basliklar": [[t, round(v)] for t, v in top],
                             "uzun": any(row_span(r)[1] - row_span(r)[0] > LONG_ROW for r in grp)})
            cnt["pc_app"] += 1
        bl, rd = block_summaries(hv["events"])
        for x in bl:
            start = from_unix(x["start"])
            b.event(f"{host}:blok:{x['block']}", "work_block", start,
                    end=from_unix(x["end"]) if x["end"] else None, tz_offset_min=_off(start),
                    title=f"Work-mode bloğu ({x['sonuc']})", payload={"host": host, **x})
            cnt["work_block"] += 1
        for x in rd:
            start = from_unix(x["start"])
            b.event(f"{host}:okuma:{x['session']}", "reading", start,
                    end=from_unix(x["end"]) if x["end"] else None, tz_offset_min=_off(start),
                    title="Okuma modu", payload={"host": host, **x})
            cnt["reading"] += 1
    st.update(cnt)
    st["olay"] = b.count
    return st
