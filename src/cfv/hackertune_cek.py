"""HackerTune izleme kopyası: ht.tunapro.xyz watch tablosu (salt-okur) → raw/hackertune/<gün>/ + processed/hackertune/.

    python -m cfv.hackertune_cek [--dry-run] [--yalniz-analiz]     (cfv-hackertune-cek.timer, her gün 00:40)

Okuma: /srv/youtube/var/yt.db (CFV_HT_DB) yalnız `?mode=ro` ile açılır (immutable=1 DEĞİL: DB WAL kipinde, immutable
WAL'ı yok sayar); dosya cp ile kopyalanmaz. Tek SELECT tek okuma işlemidir → WAL dahil tutarlı anlık görüntü (yalnız
gereken satırlar; .backup tüm DB'yi, sitenin öbür kullanıcılarıyla birlikte kopyalardı). Sahibi bp agentı `youtube`,
CFV oraya yazmaz.
Yalnız <CFV_DATA>/config/hackertune.json {"uid": ["<sha256 uid>", ...]} içindeki uid'lerin satırları alınır (repo dışı,
600); sitenin öbür kullanıcıları kopyalanmaz. Oturum, başladığı yerel güne yazılır; bugünün oturumları alınmaz.

Ham: raw/hackertune/<YYYY-MM-DD>/izleme-<sha12>.json.gz = {"tarih","uretim","sema","oturumlar":[...]} (alanlar:
cfv.sources.hackertune). Append-only: bir günün içeriği değişirse (gece yarısını geçen oturum güncellendi, sahibi
satırı düzeltti) yeni dosya yazılır, eskisi kalır; ingest en yeni `uretim`'i okur. Özet (sha12) yalnız oturumlardan
hesaplanır. Klasör 700, dosya 600; gizli geçici dosya → fsync → rename.

Türev (BAŞLIK/KANAL YOK, yalnız sayı; cfv-site /zaman ve hakem odak buradan okuyabilir):
  processed/hackertune/gunluk.tsv     gun, oturum, izlenen_dk, ders_dk, ders_disi_dk, arka_plan_dk, telefon_dk,
                                      bilgisayar_dk, ilk, son, rejim, on_plan_dk (ekranda), ders_on_plan_dk,
                                      video_dk, ses_dk (etkin kipe göre)
  processed/hackertune/oturumlar.tsv  gun, baslangic, bitis (yerel ISO), izlenen_dk, arka_plan_dk, kategori
                                      (video-ders|video), ders (0/1), mod (etkin: düşük gizli paylı audio → video),
                                      cihaz, on_plan_dk, ham_mod
  processed/hackertune/ozet.json      kapsam, toplamlar, kural sürümü, rejim notları
Ders sınıflaması her koşuda güncel öğrenme listesiyle yeniden yapılır (ham veride sınıf yok).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import fcntl
import gzip
import hashlib
import io
import json
import os
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

from cfv import db
from cfv.sources import hackertune as ht
from cfv.timeutil import DEFAULT_TZ

SRC = Path(os.environ.get("CFV_HT_DB", "/srv/youtube/var/yt.db"))
SEMA = 1
SQL = """
SELECT w.id, w.uid, w.vid, w.mode, w.started_at, w.updated_at, w.pos, w.dur, w.seconds, w.hidden_s, w.ua,
       v.title, v.channel, v.source, v.duration, json_extract(v.card, '$.content_type') AS ct
FROM watch w LEFT JOIN videos v ON v.vid = w.vid
WHERE w.uid IN ({q}) AND w.started_at IS NOT NULL
ORDER BY w.started_at, w.id
"""


def raw_dir() -> Path:
    return ht.raw_dir()


def out_dir() -> Path:
    return db.data_dir() / "processed" / "hackertune"


def uidler() -> list[str]:
    p = db.data_dir() / "config" / "hackertune.json"
    try:
        x = json.loads(p.read_text())
    except (OSError, ValueError) as e:
        raise FileNotFoundError(f"{p}: uid listesi yok/bozuk ({e.__class__.__name__})") from e
    u = x.get("uid") if isinstance(x, dict) else None
    u = [u] if isinstance(u, str) else u
    out = [s for s in (u or []) if isinstance(s, str) and s]
    if not out:
        raise FileNotFoundError(f"{p}: 'uid' boş")
    return out


def _r(x, n=1):
    return None if x is None else round(float(x), n)


def oku(src: Path, uids: list[str]) -> list[dict]:
    """watch satırları (yalnız verilen uid'ler) → oturum sözlükleri. DB salt-okur açılır, hiçbir şey yazılmaz."""
    if not src.exists():
        raise FileNotFoundError(src)
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=1")
        rows = con.execute(SQL.format(q=",".join("?" * len(uids))), uids).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        out.append({"id": r["id"], "vid": r["vid"], "mod": r["mode"], "baslangic": _r(r["started_at"], 3),
                    "guncelleme": _r(r["updated_at"], 3), "konum_sn": _r(r["pos"]), "video_sure_sn": _r(r["dur"]),
                    "izlenen_sn": _r(r["seconds"] or 0), "arka_plan_sn": _r(r["hidden_s"] or 0),
                    "cihaz": ht.cihaz(r["ua"]), "baslik": r["title"], "kanal": r["channel"],
                    "ht_kaynak": r["source"], "icerik_turu": r["ct"], "uid_sira": uids.index(r["uid"])})
    return out


def _gun(o: dict) -> str:
    return dt.datetime.fromtimestamp(o["baslangic"], DEFAULT_TZ).date().isoformat()


def digest(oturumlar: list[dict]) -> str:
    b = json.dumps(oturumlar, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(b).hexdigest()[:12]


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(p: Path, b: bytes, *, gz: bool) -> None:
    tmp = p.with_name("." + p.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(gzip.compress(b, mtime=0) if gz else b)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    _fsync_dir(p.parent)


def collect(src: Path | None = None, root: Path | None = None, *, uids: list[str] | None = None,
            today: dt.date | None = None, dry_run: bool = False) -> dict:
    src = src or SRC
    root = root or raw_dir()
    today = today or dt.datetime.now(DEFAULT_TZ).date()
    uids = uids or uidler()
    st = {"oturum": 0, "gun": 0, "yeni": 0, "ayni": 0, "bugun_atlandi": 0, "yazilan": []}
    gunler: dict[str, list[dict]] = defaultdict(list)
    for o in oku(src, uids):
        gunler[_gun(o)].append(o)
    uretim = dt.datetime.now(DEFAULT_TZ).isoformat(timespec="seconds")
    for gun, ot in sorted(gunler.items()):
        if gun >= today.isoformat():
            st["bugun_atlandi"] += len(ot)
            continue
        st["gun"] += 1
        st["oturum"] += len(ot)
        d = root / gun
        out = d / f"izleme-{digest(ot)}.json.gz"
        if out.exists():
            st["ayni"] += 1
            continue
        st["yeni"] += 1
        st["yazilan"].append(str(out.relative_to(root)))
        if dry_run:
            continue
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.mkdir(mode=0o700, exist_ok=True)
        doc = {"tarih": gun, "uretim": uretim, "sema": SEMA, "kaynak": "hackertune watch (yt.db ?mode=ro)",
               "oturumlar": ot}
        _write(out, json.dumps(doc, ensure_ascii=False).encode(), gz=True)
    return st


# ---- türev tablolar ----------------------------------------------------------------------------------------

def _tsv(rows: list[dict], cols: tuple[str, ...]) -> bytes:
    f = io.StringIO()
    w = csv.DictWriter(f, fieldnames=cols, delimiter="\t", lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return f.getvalue().encode()


GUN_SUTUN = ("gun", "oturum", "izlenen_dk", "ders_dk", "ders_disi_dk", "arka_plan_dk", "telefon_dk", "bilgisayar_dk",
             "ilk", "son", "rejim", "on_plan_dk", "ders_on_plan_dk", "video_dk", "ses_dk")
OTURUM_SUTUN = ("gun", "baslangic", "bitis", "izlenen_dk", "arka_plan_dk", "kategori", "ders", "mod", "cihaz",
                "on_plan_dk", "ham_mod")


def tablolar(root: Path | None = None, sinif: ht.Siniflayici | None = None) -> dict:
    data = ht.load(root or raw_dir())
    sinif = sinif or ht.Siniflayici()
    ot_rows, gun = [], {}
    for o in ht.oturumlar(data):
        s = dt.datetime.fromtimestamp(o["baslangic"], DEFAULT_TZ)
        e = dt.datetime.fromtimestamp(max(o.get("guncelleme") or o["baslangic"], o["baslangic"]), DEFAULT_TZ)
        g = s.date().isoformat()
        dk = float(o.get("izlenen_sn") or 0) / 60
        ark = float(o.get("arka_plan_sn") or 0) / 60
        kat = sinif.kategori(o)
        on = ht.on_plan_sn(o) / 60
        mod = ht.etkin_mod(o)
        ot_rows.append({"gun": g, "baslangic": s.isoformat(timespec="seconds"), "bitis": e.isoformat(timespec="seconds"),
                        "izlenen_dk": f"{dk:.1f}", "arka_plan_dk": f"{ark:.1f}", "kategori": kat,
                        "ders": int(kat == "video-ders"), "mod": mod, "cihaz": o.get("cihaz") or "?",
                        "on_plan_dk": f"{on:.1f}", "ham_mod": o.get("mod") or ""})
        x = gun.setdefault(g, {"gun": g, "oturum": 0, "izlenen": 0.0, "ders": 0.0, "arka": 0.0, "tel": 0.0, "pc": 0.0,
                               "on": 0.0, "ders_on": 0.0, "video": 0.0, "ses": 0.0, "ilk": s, "son": e})
        x["oturum"] += 1
        x["izlenen"] += dk
        x["ders"] += dk if kat == "video-ders" else 0
        x["arka"] += ark
        x["on"] += on
        x["ders_on"] += on if kat == "video-ders" else 0
        x["video" if mod == "video" else "ses"] += dk
        c = o.get("cihaz") or "?"
        if ht.telefon_mu(c):
            x["tel"] += dk
        elif c != "?":
            x["pc"] += dk
        x["ilk"], x["son"] = min(x["ilk"], s), max(x["son"], e)
    gun_rows = [{"gun": g, "oturum": x["oturum"], "izlenen_dk": f"{x['izlenen']:.1f}", "ders_dk": f"{x['ders']:.1f}",
                 "ders_disi_dk": f"{x['izlenen'] - x['ders']:.1f}", "arka_plan_dk": f"{x['arka']:.1f}",
                 "telefon_dk": f"{x['tel']:.1f}", "bilgisayar_dk": f"{x['pc']:.1f}",
                 "ilk": x["ilk"].strftime("%H:%M"), "son": x["son"].strftime("%H:%M"),
                 "rejim": ",".join(r["ad"] for r in ht.rejim_notlari(g)),
                 "on_plan_dk": f"{x['on']:.1f}", "ders_on_plan_dk": f"{x['ders_on']:.1f}",
                 "video_dk": f"{x['video']:.1f}", "ses_dk": f"{x['ses']:.1f}"}
                for g, x in sorted(gun.items())]
    top = sum(float(r["izlenen_dk"]) for r in gun_rows)
    ders = sum(float(r["ders_dk"]) for r in gun_rows)
    ozet = {"uretim": dt.datetime.now(DEFAULT_TZ).isoformat(timespec="seconds"), "kural_surum": ht.KURAL_SURUM,
            "kapsam": {"ilk": gun_rows[0]["gun"] if gun_rows else None, "son": gun_rows[-1]["gun"] if gun_rows else None,
                       "gun": len(gun_rows)},
            "oturum": len(ot_rows), "izlenen_dk": round(top, 1), "ders_dk": round(ders, 1),
            "kaynak": "hackertune watch (ölçüm: oynayan saniye)", "sutunlar": {"gunluk.tsv": GUN_SUTUN,
                                                                               "oturumlar.tsv": OTURUM_SUTUN},
            "rejim": [{"tarih": t, "ad": a, "not": n} for t, a, n in ht.REJIM]}
    return {"gunluk.tsv": _tsv(gun_rows, GUN_SUTUN), "oturumlar.tsv": _tsv(ot_rows, OTURUM_SUTUN),
            "ozet.json": json.dumps(ozet, ensure_ascii=False, indent=1).encode(), "_ozet": ozet}


def analiz(root: Path | None = None, out: Path | None = None, *, dry_run: bool = False,
           sinif: ht.Siniflayici | None = None) -> dict:
    out = out or out_dir()
    t = tablolar(root, sinif)
    if not dry_run:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        for ad in ("gunluk.tsv", "oturumlar.tsv", "ozet.json"):
            _write(out / ad, t[ad], gz=False)
    o = t["_ozet"]
    return {"oturum": o["oturum"], "izlenen_dk": o["izlenen_dk"], "ders_dk": o["ders_dk"], "kapsam": o["kapsam"]}


def _lock():
    p = raw_dir().parent / ".hackertune.lock"
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    f = open(p, "w")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yalniz-analiz", action="store_true", help="kopyalama yok; türev tabloları ham veriden yeniden yaz")
    a = ap.parse_args(argv)
    try:
        lk = None if a.dry_run else _lock()
    except BlockingIOError:
        print("hackertune: başka bir kopya çalışıyor", file=sys.stderr)
        return 1
    try:
        st = {} if a.yalniz_analiz else collect(dry_run=a.dry_run)
        try:
            st["analiz"] = analiz(dry_run=a.dry_run)
        except FileNotFoundError as e:
            st["analiz"] = f"ham veri yok: {e}"
    finally:
        if lk:
            lk.close()
    print(json.dumps(st, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
