"""Uyanış saati → Google Takvim. Günün (yerel) 04:00'dan sonraki ilk KENDİ WhatsApp mesajı = uyanma.

    python -m cfv.uyanis                    # bugün (timer: 04:00–14:00 her 10 dk)
    python -m cfv.uyanis --son 14 --dry-run # son 14 gün, yazmadan liste
    python -m cfv.uyanis --son 14           # geçmişi doldur

Kaynak: WhatsApp köprü deposu (CFV_WA_STORE, salt okunur). Kendi mesajı = fromMe ve senderName 'Ben';
Tuna hesabından ajan/otomasyonun attıkları ([ajan-adı] önekli) elenir (kural /srv/cfv/uyku/sinyal.py ile aynı).
Mesaj metni hiçbir yere yazılmaz; yalnız saat.

Etkinlik: primary takvim, başlık 'Uyandı', o dakikada başlar, 15 dk, davetli yok, transparency=transparent,
visibility=private, extendedProperties.private cfv=uyanis. Gün başına tek etkinlik: varsa dokunulmaz;
yalnız daha erken bir mesaj çıkarsa başlangıç öne alınır. Takvim ingest'i (sources/calendar_gcal) bu
etkinlikleri almaz (geri besleme yok).

Bugün için durum data/logs/uyanis.json'da: o gün yazıldıysa ve daha erken mesaj yoksa takvime hiç sorulmaz.
Tuna etkinliği silerse yeniden yazılmaz (durum kaydı var). Yazma gog-uyanis sarmalayıcısıyla (dar izin listesi).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from cfv.db import REPO_ROOT, data_dir
from cfv.gcal_sync import GogError, account
from cfv.timeutil import DEFAULT_TZ as TZ

STORE = Path(os.environ.get("CFV_WA_STORE", "/srv/whatsapp/messages.jsonl"))
GOG = os.environ.get("CFV_GOG_UYANIS", str(REPO_ROOT / "src" / "gsync" / "gog-uyanis"))
GUN_BASI = dt.time(4, 0)
SURE = dt.timedelta(minutes=15)
BASLIK = "Uyandı"
PROP_KEY, PROP_VAL = "cfv", "uyanis"
_FROM_ME = re.compile(r'"fromMe"\s*:\s*true')

log = logging.getLogger("cfv.uyanis")


def state_path() -> Path:
    return data_dir() / "logs" / "uyanis.json"


def log_path() -> Path:
    return data_dir() / "logs" / "uyanis.log"


def is_uyanis(e: dict) -> bool:
    return ((e.get("extendedProperties") or {}).get("private") or {}).get(PROP_KEY) == PROP_VAL


def ilk_mesajlar(gunler: set[dt.date], store: Path | None = None) -> dict[dt.date, dt.datetime]:
    """gün → o gün 04:00'dan sonraki ilk kendi mesajının dakikası (yerel saat)."""
    from cfv.sources.whatsapp_kopru import AGENT_NAME, AGENT_PREFIX
    store = store or STORE
    cand: list[tuple[dt.datetime, str]] = []
    agents: set[str] = set()
    with store.open() as f:
        for line in f:
            if not _FROM_ME.search(line):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not r.get("fromMe"):
                continue
            name = r.get("senderName") or ""
            if AGENT_NAME.fullmatch(name):
                agents.add(name)
            if name != "Ben":
                continue
            try:
                t = dt.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).astimezone(TZ)
            except (KeyError, ValueError, AttributeError):
                continue
            if t.date() in gunler and t.time() >= GUN_BASI:
                m = AGENT_PREFIX.match(r.get("text") or "")
                cand.append((t, m.group(1) if m else ""))
    out: dict[dt.date, dt.datetime] = {}
    for t, prefix in cand:
        if prefix and prefix in agents:
            continue
        t = t.replace(second=0, microsecond=0)
        if t.date() not in out or t < out[t.date()]:
            out[t.date()] = t
    return out


def gog(*args: str, timeout: int = 120) -> dict:
    cmd = [GOG, "--enable-commands=calendar", "--no-input", "--color=never", "--account", account(),
           "calendar", *args, "--json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise GogError(f"{args[0]}: {type(e).__name__}: {e}") from None
    if p.returncode != 0:
        raise GogError(f"{args[0]} rc={p.returncode}: {p.stderr.strip()[:400]}")
    try:
        return json.loads(p.stdout) if p.stdout.strip() else {}
    except json.JSONDecodeError as e:
        raise GogError(f"{args[0]}: JSON okunamadı: {e}") from None


def _gun_bas(d: dt.date) -> dt.datetime:
    return dt.datetime.combine(d, dt.time(0), TZ)


def mevcut(bas: dt.date, son: dt.date) -> dict[dt.date, dict]:
    """gün → o güne ait (en erken) cfv=uyanis etkinliği."""
    d = gog("events", "primary", "--from", _gun_bas(bas).isoformat(),
            "--to", _gun_bas(son + dt.timedelta(days=1)).isoformat(),
            "--private-prop-filter", f"{PROP_KEY}={PROP_VAL}", "--all-pages")
    out: dict[dt.date, dict] = {}
    for e in d.get("events") or []:
        if not is_uyanis(e) or e.get("status") == "cancelled" or not (e.get("start") or {}).get("dateTime"):
            continue
        s = dt.datetime.fromisoformat(e["start"]["dateTime"]).astimezone(TZ)
        if s.date() in out:
            log.warning("%s: birden çok uyanış etkinliği; en erkeni esas", s.date())
            if s >= _start(out[s.date()]):
                continue
        out[s.date()] = e
    return out


def _start(e: dict) -> dt.datetime:
    return dt.datetime.fromisoformat(e["start"]["dateTime"]).astimezone(TZ)


def _zaman(t: dt.datetime) -> list[str]:
    return ["--from", t.isoformat(), "--to", (t + SURE).isoformat()]


def olustur(t: dt.datetime) -> None:
    gog("create", "primary", "--summary", BASLIK, *_zaman(t), "--transparency", "transparent",
        "--visibility", "private", "--private-prop", f"{PROP_KEY}={PROP_VAL}", "--send-updates", "none")


def guncelle(e: dict, t: dt.datetime) -> None:
    gog("update", "primary", e["id"], *_zaman(t), "--transparency", "transparent", "--visibility", "private",
        "--send-updates", "none")


def _read_state() -> dict:
    try:
        return json.loads(state_path().read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _write_state(st: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    keep = dict(sorted(st.items())[-60:])
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.")
    with os.fdopen(fd, "w") as f:
        json.dump(keep, f, indent=1, sort_keys=True)
    os.replace(tmp, p)


def run(gunler: list[dt.date], *, dry_run: bool = False, store: Path | None = None) -> list[tuple]:
    """→ [(gün, eylem, saat 'HH:MM' | None)]; eylem: olustur | guncelle | var | yazildi | mesaj-yok."""
    ilk = ilk_mesajlar(set(gunler), store)
    st = _read_state()
    sonuc: list[tuple] = []
    sor = []
    for g in gunler:
        t = ilk.get(g)
        if t is None:
            sonuc.append((g, "mesaj-yok", None))
        elif g.isoformat() in st and st[g.isoformat()] <= t.strftime("%H:%M"):
            sonuc.append((g, "yazildi", st[g.isoformat()]))
        else:
            sor.append(g)
    if sor:
        var = mevcut(min(sor), max(sor))
        for g in sor:
            t = ilk[g]
            e = var.get(g)
            if e is None:
                eylem = "olustur"
            elif t < _start(e):
                eylem = "guncelle"
            else:
                eylem = "var"
                t = _start(e)
            if not dry_run:
                if eylem == "olustur":
                    olustur(t)
                elif eylem == "guncelle":
                    guncelle(e, t)
                st[g.isoformat()] = t.strftime("%H:%M")
            sonuc.append((g, eylem, t.strftime("%H:%M")))
        if not dry_run:
            _write_state(st)
    return sorted(sonuc)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cfv.uyanis", description=__doc__.splitlines()[0])
    ap.add_argument("--son", type=int, default=1, help="bugün dahil son N gün (varsayılan 1 = bugün)")
    ap.add_argument("--dry-run", action="store_true", help="takvime yazma, yalnız listele")
    a = ap.parse_args(argv)
    os.umask(0o077)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(log_path()), logging.StreamHandler()])
    bugun = dt.datetime.now(TZ).date()
    gunler = [bugun - dt.timedelta(days=i) for i in range(a.son - 1, -1, -1)]
    try:
        sonuc = run(gunler, dry_run=a.dry_run)
    except (GogError, OSError) as e:
        log.error("hata: %s", e)
        return 1
    for g, eylem, saat in sonuc:
        if a.dry_run or eylem in ("olustur", "guncelle") or len(gunler) > 1:
            log.info("%s %s %s%s", g, saat or "-", eylem, " (kuru)" if a.dry_run else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
