"""Telefon DNS: worktrack-pano günlük özeti (salt-okur) → raw/telefon-dns/<YYYY-MM-DD>/pano-<sha12>.json.gz.

    python -m cfv.telefon_dns_cek [--dry-run]        (cfv-telefon-dns-cek.timer, her gün 00:30)

Telefon WireGuard (wg1) ile sunucudan geçer; DNS'i worktrack-dns (dnsmasq, log-queries → journald) çözer. Journal'ı
okuyan tek toplayıcı worktrack'in kendi `worktrack-pano` işidir (00:05, /srv/worktrack/pano/topla.py; sahibi
cfv-worktrack). CFV ikinci toplayıcı yazmaz: o işin çıktısını (/srv/worktrack/veri/pano/<gün>.json; cihaz → kayıtlı
alan adı → saat → sorgu sayısı, varsa `dk5` ile 5 dk çözünürlük) olduğu gibi gz'leyip saklar. Ham sorgu satırı yok.

Append-only: bir günün dosyası sahibi tarafından yeniden üretilirse (ör. dk5 eklenip geri doldurulursa) içerik
özeti değiştiği için yeni dosya yazılır, eskisi kalır; ingest en yeni `uretim`'i okur. Bugünün dosyası alınmaz
(gün bitmeden yazılmaz). Yazım: gizli geçici dosya → fsync → rename; klasör 700, dosya 600.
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

SRC = Path(os.environ.get("CFV_TELEFON_DNS_SRC", "/srv/worktrack/veri/pano"))
DAY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")


def raw_dir() -> Path:
    return db.data_dir() / "raw" / "telefon-dns"


def digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:12]


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(p: Path, b: bytes) -> None:
    tmp = p.with_name("." + p.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(gzip.compress(b, mtime=0))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    _fsync_dir(p.parent)


def collect(src: Path | None = None, root: Path | None = None, *, today: dt.date | None = None,
            dry_run: bool = False) -> dict:
    src = src or SRC
    root = root or raw_dir()
    today = today or dt.date.today()
    st = {"kaynak_gun": 0, "yeni": 0, "ayni": 0, "bozuk": 0, "bugun_atlandi": 0, "yazilan": []}
    if not src.is_dir():
        raise FileNotFoundError(src)
    for p in sorted(src.iterdir()):
        m = DAY_RE.match(p.name)
        if not m:
            continue
        gun = m.group(1)
        if gun >= today.isoformat():
            st["bugun_atlandi"] += 1
            continue
        st["kaynak_gun"] += 1
        b = p.read_bytes()
        try:
            doc = json.loads(b)
            if doc.get("tarih") != gun or not isinstance(doc.get("cihazlar"), dict):
                raise ValueError("beklenen alanlar yok")
        except ValueError:
            st["bozuk"] += 1
            continue
        d = root / gun
        out = d / f"pano-{digest(b)}.json.gz"
        if out.exists():
            st["ayni"] += 1
            continue
        st["yeni"] += 1
        st["yazilan"].append(str(out.relative_to(root)))
        if dry_run:
            continue
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.mkdir(mode=0o700, exist_ok=True)
        _write(out, b)
    return st


def _lock():
    p = raw_dir().parent / ".telefon-dns.lock"
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    f = open(p, "w")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        lk = None if a.dry_run else _lock()
    except BlockingIOError:
        print("telefon-dns: başka bir kopya çalışıyor", file=sys.stderr)
        return 1
    try:
        st = collect(dry_run=a.dry_run)
    finally:
        if lk:
            lk.close()
    print(json.dumps(st, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
