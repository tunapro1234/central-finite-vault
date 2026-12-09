"""GitHub + sunucudaki yerel git repoları → data/raw/github/ (salt-okur, artımlı, yalnız ekleme).

İki akış, ikisi de append-only jsonl (commit başına bir satır, sha'ya göre tekil; görülen sha bir daha yazılmaz):

- ``api/commits.jsonl``: GitHub. Repo kümesi = ``user/repos`` (sahip + collaborator + org üyesi; sayfa başına
  ETag, 304 kotadan düşmez) ∪ commit aramasıyla bulunan dış public repolar (``author:<login>`` eksi kendi
  kullanıcı/org'ları). Her repo için GraphQL ile dalların uçları okunur; ucu değişen dalda
  ``history(author: <kullanıcı id>)`` sayfa sayfa yürünür, sayfadaki commit'lerin hepsi zaten görülmüşse
  durulur (yeni dal ana daldan çıktıysa eski geçmiş bir daha yazılmaz). ``pushed_at`` değişmeyen repo hiç
  sorgulanmaz. GraphQL kalan kota ``RATE_FLOOR`` altına inerse durur; kaldığı yerden sonraki saatte sürer.
- ``local/commits.jsonl``: ``scan_roots`` altındaki git repoları (worktree'ler ortak git dizinine göre
  tekilleşir). Ref'leri değişmeyen repo atlanır. Yalnız ``self_emails`` / ``agent_emails`` yazarlı commit'ler.

İnsan / agent ayrımı: mesajda ``Co-Authored-By: Claude`` (ya da Codex/Copilot/anthropic/openai) satırı, agent
kimliği (``agent_emails``) ya da Tuna'nın adresiyle ama insan adı dışında bir adla (``probot-main`` gibi) atılmış
commit = agent. Ayar (kişisel, repo dışı): ``data/config/github.json``. Yalnız okuma çağrıları: ``gh api`` GET +
GraphQL query (mutation yok). Saatlik: src/systemd/system/cfv-github-sync.*. cfv.sqlite 03:25–04:05 (borg)
arası yazılmaz; ingest bir sonraki koşuya kalır.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from cfv import db as _db

GH = os.environ.get("CFV_GH", "gh")
RATE_FLOOR = 300           # GraphQL/REST kalan kota bunun altına inince dur
HEADLINE_MAX = 200
BORG = (dt.time(3, 25), dt.time(4, 5))
TZ = ZoneInfo("Europe/Istanbul")
AI_TRAILER = re.compile(r"^co-authored-by:\s*(.+)$", re.I | re.M)
AI_NAMES = re.compile(r"claude|anthropic|codex|openai|copilot", re.I)
REPOS_PATH = "user/repos?per_page=100&affiliation=owner,collaborator,organization_member"

log = logging.getLogger("cfv.github")


class GhError(RuntimeError):
    pass


class RateLow(RuntimeError):
    pass


# ---------------------------------------------------------------- ortak

def root() -> Path:
    return _db.data_dir() / "raw" / "github"


def log_path() -> Path:
    return _db.data_dir() / "logs" / "github-sync.log"


def load_config() -> dict:
    p = _db.data_dir() / "config" / "github.json"
    cfg = json.loads(p.read_text()) if p.exists() else {}
    cfg.setdefault("self_emails", [])
    cfg.setdefault("agent_emails", [])
    cfg.setdefault("human_names", [])
    cfg.setdefault("scan_roots", [])
    cfg.setdefault("scan_exclude", ["node_modules"])
    return cfg


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_borg_window(t: dt.datetime | None = None) -> bool:
    lt = (t or _now()).astimezone(TZ).time()
    return BORG[0] <= lt < BORG[1]


def headline(message: str) -> str:
    first = (message or "").strip().splitlines()[0] if (message or "").strip() else ""
    return first[:HEADLINE_MAX]


def classify(name: str | None, email: str | None, message: str | None, cfg: dict) -> tuple[bool, str | None, list[str]]:
    """(agent mı, neden, AI ortak yazarlar)."""
    co = [m.strip() for m in AI_TRAILER.findall(message or "")]
    ai = [c for c in co if AI_NAMES.search(c)]
    if ai:
        return True, "trailer", ai
    e = (email or "").lower()
    if e in {x.lower() for x in cfg["agent_emails"]}:
        return True, "kimlik", []
    if e in {x.lower() for x in cfg["self_emails"]} and cfg["human_names"] and (name or "") not in cfg["human_names"]:
        return True, "ad", []
    return False, None, []


def _read_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                out.add(json.loads(line)["sha"])
            except (json.JSONDecodeError, KeyError):
                continue
    return out


def _append(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o600)


def _write_json(path: Path, obj) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


# ---------------------------------------------------------------- GitHub istemcisi (yalnız okuma)

class Gh:
    """`gh api` sarmalayıcı: REST GET (ETag) + GraphQL query. Testlerde sahtesi verilir."""

    def __init__(self):
        self.rates: dict[str, int] = {}  # kaynak (core/search/graphql) → kalan

    @property
    def remaining(self) -> int | None:
        v = [self.rates[k] for k in ("graphql", "core") if k in self.rates]
        return min(v) if v else None

    def _run(self, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
        try:
            return subprocess.run([GH, "api", *args], capture_output=True, text=True, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError) as e:
            raise GhError(f"gh: {type(e).__name__}: {e}") from None

    def rest(self, path: str, etag: str | None = None) -> tuple[int, str | None, object, str | None]:
        """(durum, etag, gövde, sonraki sayfa yolu). 304 → gövde None."""
        args = ["-X", "GET", "-i", path]
        if etag:
            args[2:2] = ["-H", f"If-None-Match: {etag}"]
        p = self._run(args)
        head, _, body = p.stdout.replace("\r\n", "\n").partition("\n\n")
        m = re.match(r"HTTP/\S+ (\d+)", head)
        if not m:
            raise GhError(f"{path}: yanıt okunamadı rc={p.returncode}: {p.stderr.strip()[:300]}")
        status = int(m.group(1))
        hdr = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in head.splitlines()[1:])}
        if "x-ratelimit-remaining" in hdr:
            self.rates[hdr.get("x-ratelimit-resource", "core")] = int(hdr["x-ratelimit-remaining"])
        nxt = None
        mm = re.search(r'<https://api\.github\.com/([^>]+)>;\s*rel="next"', hdr.get("link", ""))
        if mm:
            nxt = mm.group(1)
        if status == 304:
            return status, hdr.get("etag") or etag, None, nxt
        if status >= 400:
            raise GhError(f"{path}: HTTP {status}: {body[:300]}")
        try:
            data = json.loads(body) if body.strip() else None
        except json.JSONDecodeError as e:
            raise GhError(f"{path}: JSON okunamadı: {e}") from None
        return status, hdr.get("etag"), data, nxt

    def graphql(self, query: str, **variables) -> dict:
        if query.lstrip().startswith("mutation"):
            raise GhError("mutation yasak")
        args = ["graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            if v is not None:
                args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
        p = self._run(args, timeout=180)
        try:
            d = json.loads(p.stdout) if p.stdout.strip() else {}
        except json.JSONDecodeError:
            raise GhError(f"graphql rc={p.returncode}: {p.stderr.strip()[:300]}") from None
        rl = (d.get("data") or {}).get("rateLimit") or {}
        if "remaining" in rl:
            self.rates["graphql"] = rl["remaining"]
        if d.get("errors") and not d.get("data"):
            raise GhError(f"graphql: {json.dumps(d['errors'], ensure_ascii=False)[:300]}")
        return d


Q_REFS = """query($o:String!,$n:String!,$after:String){ rateLimit{remaining}
 repository(owner:$o,name:$n){ pushedAt isPrivate isFork defaultBranchRef{name}
  refs(refPrefix:"refs/heads/",first:100,after:$after){ pageInfo{hasNextPage endCursor} nodes{ name target{ oid } } } } }"""

Q_HIST = """query($o:String!,$n:String!,$ref:String!,$aid:ID!,$after:String){ rateLimit{remaining}
 repository(owner:$o,name:$n){ ref(qualifiedName:$ref){ target{ ... on Commit{
  history(first:100,after:$after,author:{id:$aid}){ pageInfo{hasNextPage endCursor}
   nodes{ oid committedDate authoredDate message additions deletions changedFilesIfAvailable author{ name email } } } } } } } }"""


def _check_rate(gh: Gh) -> None:
    if gh.remaining is not None and gh.remaining < RATE_FLOOR:
        raise RateLow(f"kalan kota {gh.remaining}")


def list_repos(gh: Gh, state: dict) -> dict[str, dict]:
    """user/repos (ETag'li sayfalar). Değişmeyen sayfa önbellekten gelir."""
    cache = state.setdefault("repo_pages", {})
    path, out, i = REPOS_PATH, {}, 0
    while path:
        old = cache.get(str(i)) or {}
        status, etag, data, nxt = gh.rest(path, old.get("etag"))
        if status == 304:
            rows, nxt = old["rows"], old.get("next")
        else:
            rows = [{"name": r["full_name"], "private": r["private"], "fork": r["fork"],
                     "pushed_at": r.get("pushed_at")} for r in data or []]
            cache[str(i)] = {"etag": etag, "rows": rows, "next": nxt}
        for r in rows:
            out[r["name"]] = r
        path, i = nxt, i + 1
    for k in [k for k in cache if int(k) >= i]:
        del cache[k]
    return out


def search_external(gh: Gh, login: str, own: set[str]) -> set[str]:
    """Kendi kullanıcı/org'ları dışındaki repolarda login'in commit'leri (public, varsayılan dal)."""
    owners = sorted({n.split("/")[0] for n in own} | {login})
    q = f"author:{login} " + " ".join(f"-user:{o}" for o in owners)
    found, page = set(), 1
    while page <= 10:  # arama en çok 1000 sonuç
        from urllib.parse import quote
        _, _, data, nxt = gh.rest(f"search/commits?q={quote(q)}&per_page=100&page={page}")
        for it in (data or {}).get("items", []):
            found.add(it["repository"]["full_name"])
        if not nxt:
            break
        page += 1
    return found


def sync_repo(gh: Gh, name: str, info: dict, rs: dict, aid: str, seen: set[str], cfg: dict) -> list[dict]:
    owner, repo = name.split("/", 1)
    heads, after = {}, None
    meta = None
    while True:
        d = gh.graphql(Q_REFS, o=owner, n=repo, after=after)
        r = (d.get("data") or {}).get("repository")
        if r is None:
            rs["gone"] = True
            return []
        meta = r
        for node in r["refs"]["nodes"]:
            if node.get("target"):
                heads[node["name"]] = node["target"]["oid"]
        if not r["refs"]["pageInfo"]["hasNextPage"]:
            break
        after = r["refs"]["pageInfo"]["endCursor"]
    rs.pop("gone", None)
    rs.pop("last_error", None)
    private = bool(meta.get("isPrivate"))
    default = (meta.get("defaultBranchRef") or {}).get("name")
    old = rs.get("heads", {})
    order = sorted(heads, key=lambda b: (b != default, b))
    rows: list[dict] = []
    done_heads = {b: o for b, o in old.items() if b in heads}
    for b in order:
        if old.get(b) == heads[b]:
            continue
        _check_rate(gh)
        after = None
        while True:
            d = gh.graphql(Q_HIST, o=owner, n=repo, ref=f"refs/heads/{b}", aid=aid, after=after)
            ref = ((d.get("data") or {}).get("repository") or {}).get("ref")
            hist = ((ref or {}).get("target") or {}).get("history")
            if not hist:
                break
            nodes = hist["nodes"]
            fresh = [n for n in nodes if n["oid"] not in seen]
            for n in fresh:
                a = n.get("author") or {}
                agent, why, co = classify(a.get("name"), a.get("email"), n.get("message"), cfg)
                rows.append({"sha": n["oid"], "repo": name, "branch": b, "private": private,
                             "committed": n["committedDate"], "authored": n.get("authoredDate"),
                             "headline": headline(n.get("message")), "additions": n.get("additions"),
                             "deletions": n.get("deletions"), "files": n.get("changedFilesIfAvailable"),
                             "author_name": a.get("name"), "author_email": a.get("email"),
                             "agent": agent, "agent_reason": why, "ai_coauthors": co or None,
                             "origin": "api", "fetched": _iso(_now())})
                seen.add(n["oid"])
            if not fresh or not hist["pageInfo"]["hasNextPage"]:
                break
            _check_rate(gh)
            after = hist["pageInfo"]["endCursor"]
        done_heads[b] = heads[b]
    rs.update(heads=done_heads, private=private, pushed_at_synced=info.get("pushed_at") or meta.get("pushedAt"))
    return rows


def sync_api(state: dict, cfg: dict, gh: Gh | None = None) -> dict:
    gh = gh or Gh()
    login = cfg.get("login")
    if not login:
        return {"status": "skip", "error": "login yok (config/github.json)"}
    path = root() / "api" / "commits.jsonl"
    seen = _read_seen(path)
    api = state.setdefault("api", {})
    if not api.get("user_id"):
        d = gh.graphql("query($l:String!){ user(login:$l){ id } }", l=login)
        api["user_id"] = d["data"]["user"]["id"]
    repos = state.setdefault("repos", {})
    added, touched, note = 0, 0, None
    try:
        listed = list_repos(gh, state)
        last_search = api.get("search_at")
        if not last_search or _now() - dt.datetime.fromisoformat(last_search.replace("Z", "+00:00")) > dt.timedelta(hours=20):
            for n in search_external(gh, login, set(listed)):
                repos.setdefault(n, {}).update(external=True)
            api["search_at"] = _iso(_now())
        for n, info in listed.items():
            repos.setdefault(n, {}).update(private=info["private"], fork=info["fork"], pushed_at=info["pushed_at"])
        names = sorted(repos, key=lambda n: (bool(repos[n].get("fork")), n))  # fork'tan önce asıl repo
        for n in names:
            rs = repos[n]
            if rs.get("gone") and n not in listed:
                continue
            if n in listed and rs.get("pushed_at_synced") and rs.get("pushed_at_synced") == rs.get("pushed_at"):
                continue
            _check_rate(gh)
            try:
                rows = sync_repo(gh, n, listed.get(n, {}), rs, api["user_id"], seen, cfg)
            except GhError as e:
                log.warning("%s: %s", n, e)
                rs["last_error"] = f"{_iso(_now())} {e}"
                continue
            _append(path, rows)  # her repodan sonra: yarıda kalırsa kaldığı yerden sürer
            added += len(rows)
            touched += 1
            if rows:
                log.info("api %s: +%d", n, len(rows))
    except RateLow as e:
        note = str(e)
        log.info("api: kota sınırı, sonraki koşuya kaldı (%s)", e)
    return {"status": "rate" if note else "ok", "added": added, "repos": len(repos), "touched": touched,
            "total": len(seen), "remaining": gh.remaining}


# ---------------------------------------------------------------- yerel git

def _git(gitdir: str, *args: str, timeout: int = 600) -> str:
    p = subprocess.run(["git", "-c", "safe.directory=*", f"--git-dir={gitdir}", *args],
                       capture_output=True, text=True, timeout=timeout, errors="replace")
    if p.returncode != 0:
        raise GhError(f"git {args[0]}: {p.stderr.strip()[:200]}")
    return p.stdout


def find_gitdirs(roots: list[str], exclude: list[str]) -> list[str]:
    """Ortak git dizinleri (worktree/submodule tekil)."""
    ex = [e.strip("/") for e in exclude]
    out = set()
    for r in roots:
        for dirpath, dirnames, filenames in os.walk(r, followlinks=False):
            rel = dirpath
            if any(f"/{e}/" in f"{rel}/" or rel.endswith(f"/{e}") for e in ex):
                dirnames[:] = []
                continue
            if ".git" in dirnames or ".git" in filenames:
                try:
                    p = subprocess.run(["git", "-c", "safe.directory=*", "-C", dirpath, "rev-parse",
                                        "--path-format=absolute", "--git-common-dir"],
                                       capture_output=True, text=True, timeout=30)
                except subprocess.TimeoutExpired:
                    continue
                if p.returncode == 0 and p.stdout.strip():
                    out.add(os.path.realpath(p.stdout.strip()))
            dirnames[:] = [d for d in dirnames if d != ".git" and not os.path.islink(os.path.join(dirpath, d))]
    return sorted(out)


def _repo_name(gitdir: str) -> str:
    try:
        url = _git(gitdir, "config", "--get", "remote.origin.url").strip()
    except GhError:
        url = ""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    if m:
        return m.group(1)
    base = Path(gitdir)
    return (base.parent if base.name == ".git" else base).name.removesuffix(".git")


def _off(iso_s: str) -> int | None:
    t = dt.datetime.fromisoformat(iso_s)
    return int(t.utcoffset().total_seconds() // 60) if t.utcoffset() is not None else None


SEP, REC = "\x1f", "\x1e"
FMT = REC + SEP.join(["%H", "%S", "%cI", "%aI", "%an", "%ae", "%B"]) + SEP


def scan_repo(gitdir: str, cfg: dict, seen: set[str]) -> list[dict]:
    emails = [e for e in cfg["self_emails"] + cfg["agent_emails"] if e]
    if not emails:
        return []
    pat = "<(" + "|".join(re.escape(e) for e in emails) + ")>"
    out = _git(gitdir, "log", "--all", "--source", "-E", "-i", f"--author={pat}",
               "--shortstat", f"--format={FMT}")
    name = _repo_name(gitdir)
    rows = []
    for chunk in out.split(REC)[1:]:
        f = chunk.split(SEP)
        if len(f) < 8:
            continue
        sha, src, cdate, adate, an, ae, msg, stat = f[:8]
        if sha in seen:
            continue
        ins = re.search(r"(\d+) insertion", stat)
        dels = re.search(r"(\d+) deletion", stat)
        files = re.search(r"(\d+) files? changed", stat)
        agent, why, co = classify(an, ae, msg, cfg)
        branch = re.sub(r"^refs/(heads|remotes)/", "", src.strip()) or None
        rows.append({"sha": sha, "repo": name, "branch": branch, "path": str(Path(gitdir)),
                     "committed": cdate, "authored": adate, "tz_offset_min": _off(cdate),
                     "headline": headline(msg), "additions": int(ins.group(1)) if ins else 0,
                     "deletions": int(dels.group(1)) if dels else 0, "files": int(files.group(1)) if files else 0,
                     "author_name": an, "author_email": ae, "agent": agent, "agent_reason": why,
                     "ai_coauthors": co or None, "origin": "local", "fetched": _iso(_now())})
        seen.add(sha)
    return rows


def sync_local(state: dict, cfg: dict) -> dict:
    path = root() / "local" / "commits.jsonl"
    seen = _read_seen(path)
    digests = state.setdefault("local", {})
    added, scanned = 0, 0
    dirs = find_gitdirs(cfg["scan_roots"], cfg["scan_exclude"])
    for g in dirs:
        try:
            refs = _git(g, "for-each-ref", "--format=%(objectname) %(refname)", timeout=60)
        except (GhError, subprocess.TimeoutExpired):
            continue
        dg = hashlib.sha1(refs.encode()).hexdigest()
        if digests.get(g) == dg:
            continue
        try:
            rows = scan_repo(g, cfg, seen)
        except (GhError, subprocess.TimeoutExpired) as e:
            log.warning("yerel %s: %s", g, e)
            continue
        _append(path, rows)
        digests[g] = dg
        added += len(rows)
        scanned += 1
        if rows:
            log.info("yerel %s: +%d", g, len(rows))
    return {"status": "ok", "added": added, "repos": len(dirs), "scanned": scanned, "total": len(seen)}


# ---------------------------------------------------------------- giriş

def setup_logging() -> None:
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if not any(isinstance(h, logging.FileHandler) for h in log.handlers):
        h = logging.FileHandler(p)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
    log.setLevel(logging.INFO)


def ingest_db() -> dict:
    from cfv import db
    from cfv.sources import github
    conn = db.connect(db.default_db_path())
    conn.execute("PRAGMA busy_timeout = 60000")
    conn.executescript(db.schema_sql())
    with conn:
        stats = github.ingest(conn)
    conn.close()
    return stats


def run(*, ingest: bool = True, api: bool = True, local: bool = True, gh: Gh | None = None) -> int:
    """Timer/CLI girişi. Her durumda 0 döner; ayrıntı log'da ve state.json'da."""
    os.umask(0o077)
    r = root()
    r.mkdir(parents=True, exist_ok=True)
    os.chmod(r, 0o700)
    setup_logging()
    lock = open(r / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("başka bir senkron sürüyor, atlandı")
        lock.close()
        return 0
    try:
        return _run_locked(r, ingest=ingest, api=api, local=local, gh=gh)
    finally:
        lock.close()


def _run_locked(r: Path, *, ingest: bool, api: bool, local: bool, gh: Gh | None) -> int:
    state_p = r / "state.json"
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    cfg = load_config()
    t0, res = time.time(), {}
    for key, on, fn in (("api", api, lambda: sync_api(state, cfg, gh)), ("local", local, lambda: sync_local(state, cfg))):
        if not on:
            continue
        try:
            res[key] = fn()
        except Exception as e:  # noqa: BLE001 — bir akışın hatası diğerini durdurmasın
            log.exception("%s: hata: %s", key, e)
            res[key] = {"status": "error", "error": f"{type(e).__name__}: {e}"[:300]}
        state.setdefault("runs", {})[key] = {"at": _iso(_now()), **res[key]}
        if res[key].get("status") in ("ok", "rate"):
            state.setdefault("last_ok", {})[key] = _iso(_now())
        _write_json(state_p, state)
    changed = any(v.get("added") for v in res.values())
    if ingest and (changed or state.get("ingest_pending")):
        if in_borg_window():
            state["ingest_pending"] = True
            log.info("borg penceresi: ingest sonraki koşuya kaldı")
        else:
            try:
                stats = ingest_db()
                state["ingest_pending"] = False
                state["last_ingest"] = _iso(_now())
                log.info("cfv.sqlite güncellendi: %s", stats)
            except Exception as e:  # noqa: BLE001
                state["ingest_pending"] = True
                log.exception("import hatası: %s", e)
        _write_json(state_p, state)
    log.info("bitti %.0f sn: %s", time.time() - t0, json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-ingest", action="store_true")
    ap.add_argument("--only", choices=["api", "local"])
    a = ap.parse_args()
    raise SystemExit(run(ingest=not a.no_ingest, api=a.only in (None, "api"), local=a.only in (None, "local")))
