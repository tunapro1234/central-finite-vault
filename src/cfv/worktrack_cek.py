"""Worktrack ham kopyası: /srv/worktrack/data/<host>/ (laptop 15 dk'da bir iter, SALT-OKUR) → raw/worktrack/.

    python -m cfv.worktrack_cek [--dry-run]       (cfv-worktrack-cek.timer, her gün 05:05)

Kaynak dosyalar laptop'taki worktrack'in (hyprsetup/worktrack) rsync kopyası; /srv/worktrack başka projenin klasörü,
hiçbir şey yazılmaz. Hedef: raw/worktrack/<YYYY-MM-DD>[-n]/<host>/ + klasörde `.tamam`:
  activity.jsonl.gz       ilk kopya ya da kaynak baştan yazıldıysa: kaynağın TAMAMI (tam satırları)
  activity-yeni.jsonl.gz  sonraki günler: önceki kopyalarda olmayan satırlar (anahtar = start ms + satır özeti)
  events.jsonl.gz, export.json.gz   küçük; değiştiyse tam kopya
  manifest.json           kaynak boyut/mtime/sha256, sayımlar, en eski/en yeni start, yeniden_yazim
"Nerede kaldım" ayrı durum dosyasından değil ham veriden okunur. Laptop dosyayı baştan yazarsa (önceki kopyanın
baş kısmı tutmuyorsa) o gün tam kopya alınır: eski ham silinmez → kayıp yok; ingest anahtarla tekilleştirir → kopya yok.
Yarım yazılmış son satır (sonunda \\n yok) alınmaz, sonraki tura kalır. Yazım atomik: gizli geçici klasör → fsync →
rename → `.tamam`. Var olan klasörün üstüne yazılmaz (aynı gün ikinci koşu <tarih>-2).
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from cfv import db

SRC_ROOT = Path(os.environ.get("CFV_WORKTRACK_SRC", "/srv/worktrack/data"))
DONE = ".tamam"
ACTIVITY = "activity.jsonl"
SMALL = ("events.jsonl", "export.json")
SNAP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d+))?$")


def raw_dir() -> Path:
    return db.data_dir() / "raw" / "worktrack"


def snapshots(root: Path | None = None) -> list[Path]:
    """Tamamlanmış (.tamam'lı) kopya klasörleri, eskiden yeniye (<tarih>, <tarih>-2, ...)."""
    root = root or raw_dir()
    if not root.is_dir():
        return []
    out = []
    for d in root.iterdir():
        m = SNAP_RE.match(d.name)
        if m and d.is_dir() and (d / DONE).exists():
            out.append(((m.group(1), int(m.group(2) or 1)), d))
    return [d for _, d in sorted(out)]


def partial_dirs(root: Path | None = None) -> list[Path]:
    """Yarım kalmış yazımlar (çökme): silinmez, sayılır."""
    root = root or raw_dir()
    return sorted(d for d in root.glob(".*.yaziliyor-*") if d.is_dir()) if root.is_dir() else []


def hosts(src: Path | None = None) -> list[str]:
    src = src or SRC_ROOT
    return sorted(d.name for d in src.iterdir() if d.is_dir() and (d / ACTIVITY).is_file()) if src.is_dir() else []


# ---- satır okuma (ingest de kullanır) ---------------------------------------------------------------------

def parse_line(line: str) -> dict | None:
    """Bir JSONL satırı; çökme kalıntısı NUL baytlar temizlenip yeniden denenir. Okunamazsa None."""
    s = line.strip()
    if not s:
        return None
    for cand in (s, s.replace("\x00", "").strip()):
        try:
            r = json.loads(cand)
        except ValueError:
            continue
        if isinstance(r, dict):
            return r
    return None


def activity_key(rec: dict) -> int | None:
    """Kararlı satır kimliği: start (ms). Kaynakta start tekil (ölçüldü 2026-11-30)."""
    try:
        return round(float(rec["start"]) * 1000)
    except (KeyError, TypeError, ValueError):
        return None


def line_id(line: str) -> str:
    return hashlib.sha1(line.strip().encode("utf-8", "replace")).hexdigest()


def complete_part(data: bytes) -> bytes:
    """Sondaki yarım satırı at (yazılırken kopyalanmış olabilir)."""
    return data[:data.rfind(b"\n") + 1]


def read_gz_lines(p: Path) -> list[str]:
    with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
        return [line.rstrip("\n") for line in f if line.strip()]


def _manifest(d: Path) -> dict:
    try:
        return json.loads((d / "manifest.json").read_text())
    except (OSError, ValueError):
        return {}


def known_state(host: str, root: Path | None = None) -> dict:
    """Bu host için ham veride zaten olan satırlar + son kopyanın kaynak özeti."""
    ids: set[str] = set()
    max_start = None
    last_manifest: dict = {}
    last_small: dict[str, str] = {}
    for snap in snapshots(root):
        hd = snap / host
        if not hd.is_dir():
            continue
        for p in sorted(hd.glob("activity*.jsonl.gz")):
            for line in read_gz_lines(p):
                ids.add(line_id(line))
                rec = parse_line(line)
                k = activity_key(rec) if rec else None
                if k is not None and (max_start is None or k > max_start):
                    max_start = k
        m = _manifest(hd)
        if m:
            last_manifest = m
            for name in SMALL:
                if name in m.get("kucuk", {}):
                    last_small[name] = m["kucuk"][name]["sha256"]
    return {"ids": ids, "max_start": max_start, "manifest": last_manifest, "small": last_small}


# ---- bir host'un planı -------------------------------------------------------------------------------------

def plan_host(host: str, src: Path, root: Path | None = None) -> dict:
    """Ne yazılacağını hesapla (yazmaz)."""
    st = known_state(host, root)
    sd = src / host
    stat = (sd / ACTIVITY).stat()
    data = complete_part((sd / ACTIVITY).read_bytes())
    lines = [ln for ln in data.decode("utf-8", "replace").split("\n") if ln.strip()]
    sha = hashlib.sha256(data).hexdigest()
    prev = st["manifest"]
    first = not prev and not st["ids"]
    rewrite = False
    if prev:
        n = prev.get("kaynak_boyut", 0)
        rewrite = len(data) < n or hashlib.sha256(data[:n]).hexdigest() != prev.get("kaynak_sha256")
    bad = 0
    starts = []
    new_lines = []
    for ln in lines:
        rec = parse_line(ln)
        k = activity_key(rec) if rec else None
        if k is None:
            bad += 1
        else:
            starts.append(k)
        if line_id(ln) not in st["ids"]:
            new_lines.append(ln)
    # kaynakta artık olmayan ama bizde olan satırlar (yalnız bilgi; ham veride durur)
    missing = 0
    if rewrite and st["ids"]:
        src_ids = {line_id(ln) for ln in lines}
        missing = len(st["ids"] - src_ids)
    mode = "tam" if (first or rewrite) else ("delta" if new_lines else "yok")
    small = {}
    for name in SMALL:
        p = sd / name
        if p.is_file():
            b = p.read_bytes()
            h = hashlib.sha256(b).hexdigest()
            if h != st["small"].get(name):
                small[name] = b
    manifest = {
        "host": host, "kip": mode, "yeniden_yazim": rewrite,
        "kaynak_boyut": len(data), "kaynak_sha256": sha, "kaynak_mtime": int(stat.st_mtime),
        "kaynak_satir": len(lines), "bozuk": bad,
        "yeni_satir": len(new_lines), "kaynakta_olmayan": missing,
        "en_eski_start": min(starts) / 1000 if starts else None,
        "en_yeni_start": max(starts) / 1000 if starts else None,
        "onceki_en_yeni_start": st["max_start"] / 1000 if st["max_start"] is not None else None,
    }
    return {"manifest": manifest, "data": data, "new_lines": new_lines, "small": small}


# ---- yazım -------------------------------------------------------------------------------------------------

def _write(p: Path, b: bytes, *, gz: bool) -> dict:
    payload = gzip.compress(b, mtime=0) if gz else b
    with open(p, "xb") as f:  # x: asla üzerine yazma
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    return {"boyut": len(b), "sha256": hashlib.sha256(b).hexdigest()}


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _target(root: Path, today: dt.date) -> Path:
    base = today.isoformat()
    d, n = root / base, 1
    while d.exists():
        n += 1
        d = root / f"{base}-{n}"
    return d


def collect(src: Path | None = None, root: Path | None = None, *, today: dt.date | None = None,
            dry_run: bool = False) -> dict:
    """Tüm host'lar için yeni ham kopyayı al. Döner: sayımlar (başlık/içerik yok)."""
    src, root = src or SRC_ROOT, root or raw_dir()
    today = today or dt.date.today()
    out: dict = {"hostlar": {}, "yarim_klasor": len(partial_dirs(root))}
    plans = {}
    for h in hosts(src):
        p = plan_host(h, src, root)
        plans[h] = p
        m = p["manifest"]
        out["hostlar"][h] = {k: m[k] for k in ("kip", "yeniden_yazim", "kaynak_satir", "bozuk", "yeni_satir",
                                              "kaynakta_olmayan", "en_yeni_start")}
        out["hostlar"][h]["kucuk_degisen"] = sorted(p["small"])
    todo = {h: p for h, p in plans.items() if p["manifest"]["kip"] != "yok" or p["small"]}
    if dry_run or not todo:
        out["yazilan"] = None
        return out
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".{today.isoformat()}.yaziliyor-{os.getpid()}"
    tmp.mkdir()
    for h, p in todo.items():
        hd = tmp / h
        hd.mkdir()
        m = p["manifest"]
        files = {}
        if m["kip"] == "tam":
            files[ACTIVITY + ".gz"] = _write(hd / (ACTIVITY + ".gz"), p["data"], gz=True)
        elif m["kip"] == "delta":
            body = "".join(ln + "\n" for ln in p["new_lines"]).encode("utf-8")
            files["activity-yeni.jsonl.gz"] = _write(hd / "activity-yeni.jsonl.gz", body, gz=True)
        m["dosyalar"] = files
        m["kucuk"] = {name: _write(hd / (name + ".gz"), b, gz=True) for name, b in p["small"].items()}
        m["alindi"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _write(hd / "manifest.json", json.dumps(m, ensure_ascii=False, indent=1).encode(), gz=False)
        _fsync_dir(hd)
    _fsync_dir(tmp)
    final = _target(root, today)
    os.rename(tmp, final)  # aynı dosya sistemi: atomik
    _write(final / DONE, b"", gz=False)
    _fsync_dir(final)
    _fsync_dir(root)
    out["yazilan"] = final.name
    return out


def _lock():
    p = db.data_dir() / "processed" / "worktrack" / ".cek.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="yalnız say, hiçbir şey yazma")
    args = ap.parse_args(argv)
    lk = None if args.dry_run else _lock()  # noqa: F841
    if not hosts():
        print(json.dumps({"hata": f"kaynak yok: {SRC_ROOT}/<host>/{ACTIVITY}"}, ensure_ascii=False))
        return 1
    print(json.dumps(collect(dry_run=args.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
