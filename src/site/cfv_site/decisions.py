"""Tuna'nın eşleşme kararları — cfv.sqlite'tan AYRI dosya (data/config/decisions.sqlite).

cfv.sqlite her ingest'te baştan üretilir; kararlar orada tutulursa kaybolur. Bu yüzden kararlar
person.id'ye değil kararlı anahtara, (source_kind, alias) çiftine bağlanır.
Satır hiç silinmez: geri alma `undone_at` doldurur. Geçerli karar = çiftin geri alınmamış son satırı.
"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import threading
from pathlib import Path

from cfv import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS decision (
    id        INTEGER PRIMARY KEY,
    at        TEXT NOT NULL,
    a_kind    TEXT NOT NULL, a_alias TEXT NOT NULL,
    b_kind    TEXT NOT NULL, b_alias TEXT NOT NULL,
    verdict   TEXT NOT NULL CHECK (verdict IN ('same', 'different')),
    undone_at TEXT,
    note      TEXT
);
CREATE INDEX IF NOT EXISTS decision_pair ON decision (a_kind, a_alias, b_kind, b_alias);
"""

Key = tuple[str, str]  # (source_kind, alias)


def default_path() -> Path:
    """CFV_SITE_DECISIONS varsa o (gerçek veri modunda servis durum dizini: veri klasörüne yazılmaz)."""
    if os.environ.get("CFV_SITE_DECISIONS"):
        return Path(os.environ["CFV_SITE_DECISIONS"])
    return db.data_dir() / "config" / "decisions.sqlite"


def ordered(a: Key, b: Key) -> tuple[Key, Key]:
    return (a, b) if a <= b else (b, a)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Decisions:
    def __init__(self, path: Path | None = None):
        self.path = path or default_path()
        self._lock = threading.Lock()
        self.version = 0  # her yazmada artar → model önbelleği yenilenir

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        conn = sqlite3.connect(self.path)
        if new:
            os.chmod(self.path, 0o600)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        return conn

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM decision ORDER BY id")]

    def effective(self) -> dict[tuple[Key, Key], dict]:
        """Çift → geçerli (geri alınmamış en son) karar."""
        out: dict[tuple[Key, Key], dict] = {}
        for r in self.all():
            if r["undone_at"]:
                continue
            out[((r["a_kind"], r["a_alias"]), (r["b_kind"], r["b_alias"]))] = r
        return out

    def add(self, a: Key, b: Key, verdict: str, note: str | None = None) -> int:
        if verdict not in ("same", "different"):
            raise ValueError("verdict")
        if a == b:
            raise ValueError("aynı takma ad")
        a, b = ordered(a, b)
        with self._lock, self._conn() as conn:
            # aynı çiftin önceki geçerli kararı geri alınmış sayılır (tek geçerli karar kalsın)
            now = _now()
            conn.execute(
                "UPDATE decision SET undone_at=? WHERE undone_at IS NULL AND a_kind=? AND a_alias=? "
                "AND b_kind=? AND b_alias=?", (now, *a, *b))
            rid = conn.execute(
                "INSERT INTO decision (at, a_kind, a_alias, b_kind, b_alias, verdict, note) "
                "VALUES (?,?,?,?,?,?,?)", (now, *a, *b, verdict, note)).lastrowid
            self.version += 1
            return rid

    def undo(self, decision_id: int) -> bool:
        with self._lock, self._conn() as conn:
            n = conn.execute("UPDATE decision SET undone_at=? WHERE id=? AND undone_at IS NULL",
                             (_now(), decision_id)).rowcount
            self.version += 1
            return n == 1


class KimlikKararlar:
    """Kararlar cfv-kimlik'in kimlik.sqlite'ında (9 Ara 2026; sözleşme /srv/cfv/arayuz/KIMLIK-KUYRUK.md).

    Decisions ile aynı arayüz. Yazma cfv.kimlik.karar_yaz / geri_al (şema onda); okuma salt okunur. Açılışta
    eski decisions.sqlite bir kez göçürülür (cfv.kimlik.sync_decisions: yalnız ekler, hiç silmez); eski dosya kalır."""

    def __init__(self, path: Path, site_path: Path | None = None):
        from cfv import kimlik
        self.path = path
        self._lock = threading.Lock()
        self.version = 0
        if site_path is not None and site_path.exists():
            try:
                k = kimlik.open_kimlik(path)
                try:
                    kimlik.sync_decisions(k, site_path)
                finally:
                    k.close()
            except (OSError, sqlite3.Error) as e:      # yazma izni yoksa site yine açılır; göçü cfv-kimlik yapar
                import sys
                print(f"kimlik: decisions göçü atlandı ({type(e).__name__})", file=sys.stderr)

    def all(self) -> list[dict]:
        try:
            with sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) as c:
                c.row_factory = sqlite3.Row
                return [dict(r) for r in c.execute(
                    "SELECT id, at, a_kind, a_alias, b_kind, b_alias, verdict, undone_at, note FROM decision ORDER BY id")]
        except sqlite3.Error:
            return []

    effective = Decisions.effective

    def add(self, a: Key, b: Key, verdict: str, note: str | None = None) -> int:
        from cfv import kimlik
        if verdict not in ("same", "different"):
            raise ValueError("verdict")
        if a == b:
            raise ValueError("aynı takma ad")
        with self._lock:
            rid = kimlik.karar_yaz(a, b, verdict, kaynak="site", note=note, path=self.path)
            self.version += 1
            return rid

    def undo(self, decision_id: int) -> bool:
        from cfv import kimlik
        with self._lock:
            ok = kimlik.geri_al(decision_id, path=self.path)
            self.version += 1
            return ok


def varsayilan() -> Decisions | KimlikKararlar:
    """CFV_KIMLIK_KARAR=1 ve CFV_KIMLIK dosyası varsa kararlar kimlik.sqlite'a; yoksa eski decisions.sqlite.
    Bayrak ayrı: servis o dizine yazabilmeli (ReadWritePaths); yazamıyorsa kararlar kaybolmasın diye eskisi kalır."""
    p = os.environ.get("CFV_KIMLIK")
    if p and Path(p).exists() and os.environ.get("CFV_KIMLIK_KARAR") == "1":
        return KimlikKararlar(Path(p), default_path())
    return Decisions()
