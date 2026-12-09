"""GitHub + yerel git commit'leri → 'commit' event'leri.

Ham veri: data/raw/github/{api,local}/commits.jsonl (bkz. cfv.github_sync). İki akış sha'ya göre birleşir:
GitHub kaydı esastır (repo adı, dal, satır sayıları), yerel kayıt tz ofsetini ve yerel yolu ekler; agent
bayrağı iki taraftan biri agent diyorsa agent. Etiketler: 'kod' + 'agent' ya da 'insan'.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from cfv import db
from cfv.ingest import Batch

IMPORTER = "cfv.sources.github@1"


def default_root() -> Path:
    return db.data_dir() / "raw" / "github"


def _rows(path: Path):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue  # yarım yazılmış son satır: sonraki koşuda tamamlanır


def merged(root: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in _rows(root / "api" / "commits.jsonl"):
        out.setdefault(r["sha"], dict(r, origins=["api"]))
    for r in _rows(root / "local" / "commits.jsonl"):
        cur = out.get(r["sha"])
        if cur is None:
            out[r["sha"]] = dict(r, origins=["local"])
            continue
        if "local" not in cur["origins"]:
            cur["origins"].append("local")
            cur["path"] = r.get("path")
            if cur.get("tz_offset_min") is None:
                cur["tz_offset_min"] = r.get("tz_offset_min")
            if r.get("agent") and not cur.get("agent"):
                cur.update(agent=True, agent_reason=r.get("agent_reason"), ai_coauthors=r.get("ai_coauthors"))
    return out


def ingest(conn, root: Path | None = None) -> dict:
    root = root or default_root()
    if not (root / "api" / "commits.jsonl").exists() and not (root / "local" / "commits.jsonl").exists():
        raise FileNotFoundError(root / "{api,local}/commits.jsonl")
    state_p = root / "state.json"
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    snap = max((state.get("last_ok") or {}).values(), default=None)
    batch = Batch(conn, "github", root, IMPORTER, snapshot=snap)
    stats = {"commits": 0, "agent": 0, "insan": 0, "repos": set()}
    for sha, r in sorted(merged(root).items(), key=lambda kv: (kv[1]["committed"], kv[0])):
        t = dt.datetime.fromisoformat(r["committed"].replace("Z", "+00:00"))
        repo = r.get("repo") or "?"
        eid = batch.event(sha, "commit", t, tz_offset_min=r.get("tz_offset_min"),
                          title=f"{repo}: {r.get('headline') or ''}".strip(),
                          payload={k: r.get(k) for k in (
                              "repo", "branch", "private", "additions", "deletions", "files", "agent",
                              "agent_reason", "ai_coauthors", "authored", "origins", "path")
                              if r.get(k) is not None})
        who = "agent" if r.get("agent") else "insan"
        batch.tag(eid, "kod", who)
        stats[who] += 1
        stats["commits"] += 1
        stats["repos"].add(repo)
    stats["repos"] = len(stats["repos"])
    return stats
