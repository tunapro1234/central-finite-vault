"""GitHub + yerel git commit'leri: cfv.github_sync (API sahte istemci, yerel geçici git repo) + sources/github.

Tüm veri uydurma: kişi, adres, repo adları gerçek değildir.
"""

import datetime as dt
import json
import subprocess

import pytest

from cfv import db
from cfv import github_sync as gs
from cfv.sources import github as src

CFG = {"login": "ornek-kul", "self_emails": ["ben@ornek.test"], "agent_emails": ["bot@ornek.test"],
       "human_names": ["Ornek Kisi"], "scan_roots": [], "scan_exclude": ["node_modules"]}


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "config").mkdir(parents=True)
    monkeypatch.setenv("CFV_DATA", str(d))
    return d


# ---------------------------------------------------------------- sınıflama

def test_classify():
    assert gs.classify("Ornek Kisi", "ben@ornek.test", "fix\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>", CFG) \
        == (True, "trailer", ["Claude Opus 5.5 <noreply@anthropic.com>"])
    assert gs.classify("Ornek Kisi", "ben@ornek.test", "fix\n\nCo-authored-by: Ali <ali@x.test>", CFG) == (False, None, [])
    assert gs.classify("bot", "bot@ornek.test", "x", CFG)[:2] == (True, "kimlik")
    assert gs.classify("ornek-ajan", "ben@ornek.test", "x", CFG)[:2] == (True, "ad")
    assert gs.classify("Ornek Kisi", "BEN@ornek.test", "x", CFG) == (False, None, [])


def test_headline_and_borg():
    assert gs.headline("  ilk satır\n\ngövde") == "ilk satır"
    assert gs.headline("") == ""
    tr = dt.timezone(dt.timedelta(hours=3))
    assert gs.in_borg_window(dt.datetime(2026, 1, 1, 3, 30, tzinfo=tr))
    assert not gs.in_borg_window(dt.datetime(2026, 1, 1, 4, 5, tzinfo=tr))
    assert not gs.in_borg_window(dt.datetime(2026, 1, 1, 3, 24, tzinfo=tr))


# ---------------------------------------------------------------- sahte GitHub

def node(oid, when, msg="iş", name="Ornek Kisi", email="ben@ornek.test", add=3, dele=1):
    return {"oid": oid, "committedDate": when, "authoredDate": when, "message": msg, "additions": add,
            "deletions": dele, "changedFilesIfAvailable": 1, "author": {"name": name, "email": email}}


class FakeGh:
    """repos: ad → {pushed, private, fork, branches: {dal: [node, ...] (yeniden eskiye)}}."""

    def __init__(self, repos, external=()):
        self.repos, self.external = repos, list(external)
        self.rates = {"graphql": 5000}
        self.calls = []

    @property
    def remaining(self):
        return self.rates["graphql"]

    def rest(self, path, etag=None):
        self.calls.append(("rest", path, etag))
        if path.startswith("user/repos"):
            tag = json.dumps(sorted((k, v["pushed"]) for k, v in self.repos.items() if k not in self.external))
            if etag == tag:
                return 304, etag, None, None
            return 200, tag, [{"full_name": k, "private": v.get("private", False), "fork": v.get("fork", False),
                               "pushed_at": v["pushed"]} for k, v in self.repos.items()
                              if k not in self.external], None
        if path.startswith("search/commits"):
            return 200, None, {"items": [{"repository": {"full_name": n}} for n in self.external]}, None
        raise AssertionError(path)

    def graphql(self, query, **v):
        self.calls.append(("gql", v.get("n"), v.get("ref"), v.get("after")))
        self.rates["graphql"] -= 1
        if "user(login" in query:
            return {"data": {"user": {"id": "U_1"}}}
        r = self.repos.get(f"{v['o']}/{v['n']}")
        if r is None:
            return {"data": {"repository": None}}
        if "refs(" in query:
            return {"data": {"repository": {
                "pushedAt": r["pushed"], "isPrivate": r.get("private", False), "isFork": r.get("fork", False),
                "defaultBranchRef": {"name": "main"},
                "refs": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                         "nodes": [{"name": b, "target": {"oid": ns[0]["oid"] if ns else "0" * 40}}
                                   for b, ns in r["branches"].items()]}}}}
        assert v["aid"] == "U_1"
        ns = r["branches"][v["ref"].removeprefix("refs/heads/")]
        start = int(v.get("after") or 0)
        page = ns[start:start + 2]  # sayfa boyu 2: sayfalama denensin
        return {"data": {"repository": {"ref": {"target": {"history": {
            "pageInfo": {"hasNextPage": start + 2 < len(ns), "endCursor": str(start + 2)}, "nodes": page}}}}}}


def api_rows(data):
    p = data / "raw" / "github" / "api" / "commits.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_sync_api_incremental(data):
    (data / "config" / "github.json").write_text(json.dumps(CFG))
    old = [node(f"o{i}", f"2025-12-{10 + i}T10:00:00Z") for i in range(6, 0, -1)]
    main = [node("c3", "2026-01-03T10:00:00Z", "üç\n\nCo-Authored-By: Claude <noreply@anthropic.com>"),
            node("c2", "2026-01-02T10:00:00Z"), node("c1", "2026-01-01T10:00:00Z"), *old]
    repos = {"ornek-kul/a": {"pushed": "p1", "private": True, "branches": {"main": main, "dal": [main[1], main[2]]}},
             "ornek-kul/a-fork": {"pushed": "p1", "fork": True, "branches": {"main": main[1:]}},
             "baska/dis": {"pushed": "p1", "branches": {"main": [node("d1", "2026-01-05T09:00:00Z")]}}}
    gh = FakeGh(repos, external=["baska/dis"])
    gs.run(ingest=False, local=False, gh=gh)
    rows = api_rows(data)
    assert sorted(r["sha"] for r in rows) == ["c1", "c2", "c3", "d1", *sorted(o["oid"] for o in old)]  # dal + fork tekrar yazmaz
    c3 = next(r for r in rows if r["sha"] == "c3")
    assert (c3["agent"], c3["agent_reason"], c3["private"], c3["branch"], c3["repo"]) == \
        (True, "trailer", True, "main", "ornek-kul/a")
    # ikinci koşu: hiçbir şey değişmedi → user/repos 304, asıl repolar sorgulanmaz, yeni satır yok
    gh.calls.clear()
    gs.run(ingest=False, local=False, gh=gh)
    assert len(api_rows(data)) == 10
    assert ("rest", gs.REPOS_PATH, gh.calls[0][2]) == gh.calls[0] and gh.calls[0][2]
    assert not [c for c in gh.calls if c[0] == "gql" and c[1] in ("a", "a-fork")]
    # yeni push: yalnız yeni commit eklenir, eski sayfaya inilmez
    main.insert(0, node("c4", "2026-01-06T10:00:00Z", name="ornek-ajan"))
    repos["ornek-kul/a"]["pushed"] = "p2"
    gh.calls.clear()
    gs.run(ingest=False, local=False, gh=gh)
    rows = api_rows(data)
    assert [r["sha"] for r in rows][-1] == "c4" and len(rows) == 11
    assert rows[-1]["agent_reason"] == "ad"
    hist = [c for c in gh.calls if c[0] == "gql" and c[2] == "refs/heads/main" and c[1] == "a"]
    assert len(hist) == 2  # tamamı görülmüş ilk sayfada durur (2. sayfa: c2,c1)


def test_sync_api_rate_floor(data):
    (data / "config" / "github.json").write_text(json.dumps(CFG))
    repos = {"ornek-kul/a": {"pushed": "p1", "branches": {"main": [node("c1", "2026-01-01T10:00:00Z")]}}}
    gh = FakeGh(repos)
    gh.rates["graphql"] = gs.RATE_FLOOR - 1
    gs.run(ingest=False, local=False, gh=gh)
    st = json.loads((data / "raw" / "github" / "state.json").read_text())
    assert st["runs"]["api"]["status"] == "rate" and api_rows(data) == []
    gh.rates["graphql"] = 5000
    gs.run(ingest=False, local=False, gh=gh)
    assert [r["sha"] for r in api_rows(data)] == ["c1"]


# ---------------------------------------------------------------- yerel git

def git(cwd, *a, env=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, env=env)


def commit(repo, msg, name, email, when, fname="a.txt", text="x\n"):
    (repo / fname).write_text(text)
    git(repo, "add", fname)
    import os
    env = dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name,
               GIT_COMMITTER_EMAIL=email, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    git(repo, "commit", "-q", "-m", msg, env=env)


def test_sync_local(data, tmp_path):
    scan = tmp_path / "srv"
    repo = scan / "proje"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "remote", "add", "origin", "git@github.com:ornek-kul/proje.git")
    commit(repo, "insan işi", "Ornek Kisi", "ben@ornek.test", "2026-02-01T10:00:00+03:00", text="a\nb\n")
    commit(repo, "agent işi\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>", "Ornek Kisi",
           "ben@ornek.test", "2026-02-01T11:00:00+03:00", text="a\n")
    commit(repo, "yabancı", "Baska", "baska@x.test", "2026-02-01T12:00:00+03:00", text="z\n")
    git(repo, "worktree", "add", "-q", str(scan / "wt"), "-b", "yan")
    commit(scan / "wt", "bot", "bot", "bot@ornek.test", "2026-02-02T09:00:00+03:00", fname="b.txt")
    (scan / "node_modules" / "x").mkdir(parents=True)
    git(scan / "node_modules" / "x", "init", "-q")
    cfg = dict(CFG, scan_roots=[str(scan)])
    (data / "config" / "github.json").write_text(json.dumps(cfg))
    gs.run(ingest=False, api=False)
    p = data / "raw" / "github" / "local" / "commits.jsonl"
    rows = [json.loads(x) for x in p.read_text().splitlines()]
    by = {r["headline"]: r for r in rows}
    assert set(by) == {"insan işi", "agent işi", "bot"}
    assert by["insan işi"]["agent"] is False and by["insan işi"]["additions"] == 2
    assert by["agent işi"]["agent_reason"] == "trailer" and by["agent işi"]["deletions"] == 1
    assert by["bot"]["agent_reason"] == "kimlik" and by["bot"]["branch"] == "yan"
    assert by["insan işi"]["repo"] == "ornek-kul/proje" and by["insan işi"]["tz_offset_min"] == 180
    st = json.loads((data / "raw" / "github" / "state.json").read_text())
    assert st["runs"]["local"]["repos"] == 1  # worktree tekil, node_modules atlandı
    before = p.read_text()
    gs.run(ingest=False, api=False)  # ref değişmedi → atlanır, dosya aynı (yalnız ekleme)
    assert p.read_text() == before
    commit(repo, "yeni", "Ornek Kisi", "ben@ornek.test", "2026-02-03T10:00:00+03:00", text="q\n")
    gs.run(ingest=False, api=False)
    assert p.read_text().startswith(before) and p.read_text().count("\n") == 4


# ---------------------------------------------------------------- ingest

def test_ingest_merge(data):
    root = data / "raw" / "github"
    (root / "api").mkdir(parents=True)
    (root / "local").mkdir()
    api = [{"sha": "s1", "repo": "ornek-kul/a", "branch": "main", "private": False, "committed": "2026-03-01T21:30:00Z",
            "headline": "bir", "additions": 5, "deletions": 2, "agent": False, "origin": "api"},
           {"sha": "s2", "repo": "ornek-kul/a", "branch": "main", "committed": "2026-03-02T08:00:00Z",
            "headline": "iki", "agent": True, "agent_reason": "trailer", "origin": "api"}]
    loc = [{"sha": "s1", "repo": "a", "branch": "main", "committed": "2026-03-02T00:30:00+03:00",
            "tz_offset_min": 180, "headline": "bir", "agent": True, "agent_reason": "ad", "path": "/x/.git",
            "origin": "local"},
           {"sha": "s3", "repo": "yerel", "committed": "2026-03-03T10:00:00+03:00", "tz_offset_min": 180,
            "headline": "üç", "agent": False, "origin": "local"}]
    (root / "api" / "commits.jsonl").write_text("".join(json.dumps(r) + "\n" for r in api))
    (root / "local" / "commits.jsonl").write_text("".join(json.dumps(r) + "\n" for r in loc) + '{"sha": "yarim')
    conn = db.connect(data / "processed" / "cfv.sqlite")
    conn.executescript(db.schema_sql())
    with conn:
        st = src.ingest(conn)
    assert st == {"commits": 3, "agent": 2, "insan": 1, "repos": 2}
    ev = {r[0]: r[1:] for r in conn.execute("SELECT external_id, kind, local_date, title, payload FROM event")}
    assert ev["s1"][0] == "commit" and ev["s1"][1] == "2026-03-02"  # yerel ofset → İstanbul günü
    assert ev["s1"][2] == "ornek-kul/a: bir"
    p = json.loads(ev["s1"][3])
    assert p["origins"] == ["api", "local"] and p["agent"] is True and p["additions"] == 5
    tags = {r[0] for r in conn.execute("SELECT t.tag FROM tag t JOIN event e ON e.id=t.event_id WHERE e.external_id='s3'")}
    assert tags == {"kod", "insan"}
    with conn:  # yeniden ingest: çift yok
        src.ingest(conn)
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == 3


def test_ingest_missing(data):
    conn = db.connect(data / "processed" / "cfv.sqlite")
    conn.executescript(db.schema_sql())
    with pytest.raises(FileNotFoundError):
        src.ingest(conn)
