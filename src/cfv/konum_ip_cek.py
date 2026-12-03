"""Konum sinyali (ağ): sshd journal + nginx erişim logu → raw/konum-ip/<YYYY-MM-DD>/ (günlük, append-only).

    python -m cfv.konum_ip_cek [--dry-run]        (cfv-konum-ip-cek.timer, her gün 05:07)

sshd ve nginx logları ~2 haftada döner, geçmiş kaybolur. Bu modül biten her günü (bugünden önceki, ham kopyası
olmayan her gün: ilk koşuda loglarda kalan bütün geçmiş, sonra her gün dün) saatlik sayıma çevirip saklar:
  saatlik.tsv    tarih  saat  cihaz  sinif  istek   (yerel saat Europe/Istanbul; sıfır satır yazılmaz)
  manifest.json  kaynak kapsamı (tam/kismi/yok), okunan/eşleşen/atlanan sayıları, kural sürümü (IP YOK)
  .tamam         klasör tamam (yazım: gizli geçici klasör → fsync → rename → .tamam; var olan güne dokunulmaz)
HAM IP YAZILMAZ, yalnız sınıf: OKUL / EV / MOBIL / DIGER. Yerel/özel adresler (LAN, tailscale CGNAT, loopback) yer
söylemez → sayılmaz, manifest'te `yerel` olarak sayılır.

Cihazlar:
  laptop-ssh    sshd "Accepted ... for <ssh_kullanici>" (laptop worktrack rsync'i 15 dk'da bir bağlanır)
  iphone-nginx  nginx, UA ~ iphone_ua (iOS sürümüne bağlı: iOS güncellenince ayardan değiştirilir; manifest'teki
                `iphone_diger_surum` bunun için tutulur)
  laptop-nginx  nginx, UA ~ laptop_ua, HeadlessChrome değil
nginx'e herkes gelir; cihaz yalnız UA'dan anlaşılır. Bu yüzden bir nginx isteği yalnız EV/OKUL sınıfındaysa ya da
basic-auth kullanıcısı web_kullanici içindeyse sayılır (MOBIL/DIGER'deki rastgele ziyaretçi Tuna sanılmasın).
**laptop-nginx EV hiç sayılmaz:** ev IP'si sunucunun kendi dış IP'si; sunucudaki tarayıcı araçları aynı Linux Chrome
UA'sı ve aynı basic-auth ile istek atıyor (2026-12-03 ölçüldü) → ayırt edilemez. Laptop evde mi: laptop-ssh EV.

Ayar (repo dışı; ev IP'si koda gömülmez): data/config/konum-ip.json
  {"ev": ["<ip>/32"], "okul": ["<cidr>"], "mobil": ["<cidr>", ...], "iphone_ua": "regex",
   "laptop_ua": "regex", "ssh_kullanici": ["..."], "web_kullanici": ["..."]}
`ev` ve `okul` zorunlu (yoksa hata: sessizce DIGER sayılmasın; repo açık, ağlar koda yazılmaz); diğerlerinin
varsayılanı aşağıda.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import glob
import gzip
import ipaddress
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from cfv import db
from cfv.timeutil import DEFAULT_TZ

KURAL_SURUM = 1
DONE = ".tamam"
SINIFLAR = ("OKUL", "EV", "MOBIL", "DIGER")
CIHAZLAR = ("laptop-ssh", "iphone-nginx", "laptop-nginx")
NGINX_DIR = Path(os.environ.get("CFV_NGINX_LOGS", "/var/log/nginx"))
NGINX_GLOBS = ("*access.log*", "video-visitors.log*")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VARSAYILAN = {"mobil": [], "iphone_ua": r"iPhone OS 18_7\b",
              "laptop_ua": r"X11; Linux x86_64", "ssh_kullanici": ["tunapro"], "web_kullanici": ["tuna"]}
SSH_RE = re.compile(r"^Accepted \S+ for (\S+) from (\S+) port \d+")
NGINX_RE = re.compile(r'^(\S+) \S+ (\S+) \[(\d{2}/\w{3}/\d{4}:\d{2}:\d{2}:\d{2} [+-]\d{4})\] "[^"]*" \d{3} \S+ '
                      r'"[^"]*" "([^"]*)"')
# video-visitors.log: IP [zaman] "istek" durum "UA" ref=".." xff=".." lang=".." cf_ip=".." country=".."
VIDEO_RE = re.compile(r'^(\S+) \[(\d{2}/\w{3}/\d{4}:\d{2}:\d{2}:\d{2} [+-]\d{4})\] "[^"]*" \d{3} "([^"]*)"'
                      r'(?:.* cf_ip="([^"]*)")?')
IOS_RE = re.compile(r"iPhone OS \d+")


def raw_dir() -> Path:
    return db.data_dir() / "raw" / "konum-ip"


def config_path() -> Path:
    return db.data_dir() / "config" / "konum-ip.json"


# ---- ayar / sınıf ------------------------------------------------------------------------------------------

@dataclass
class Ayar:
    ev: list = field(default_factory=list)
    okul: list = field(default_factory=list)
    mobil: list = field(default_factory=list)
    iphone_ua: re.Pattern = None
    laptop_ua: re.Pattern = None
    ssh_kullanici: frozenset = frozenset()
    web_kullanici: frozenset = frozenset()

    @classmethod
    def from_dict(cls, d: dict) -> Ayar:
        x = {**VARSAYILAN, **d}
        for need in ("ev", "okul"):
            if not x.get(need):
                raise ValueError(f"konum-ip ayarında '{need}' yok (data/config/konum-ip.json)")

        def nets(v):
            return [ipaddress.ip_network(n, strict=False) for n in v]
        return cls(ev=nets(x["ev"]), okul=nets(x["okul"]), mobil=nets(x["mobil"]),
                   iphone_ua=re.compile(x["iphone_ua"]), laptop_ua=re.compile(x["laptop_ua"]),
                   ssh_kullanici=frozenset(x["ssh_kullanici"]), web_kullanici=frozenset(x["web_kullanici"]))

    def surum(self) -> dict:
        """Manifest'e giren ayar özeti: kural metinleri ve ağ SAYILARI (ağın kendisi yazılmaz)."""
        return {"kural": KURAL_SURUM, "ev_ag": len(self.ev), "okul_ag": len(self.okul), "mobil_ag": len(self.mobil),
                "iphone_ua": self.iphone_ua.pattern, "laptop_ua": self.laptop_ua.pattern}


def load_config(p: Path | None = None) -> Ayar:
    p = p or config_path()
    try:
        d = json.loads(p.read_text())
    except FileNotFoundError:
        raise ValueError(f"ayar yok: {p}") from None
    return Ayar.from_dict(d)


def sinif(ip: str, ayar: Ayar) -> str | None:
    """IP → OKUL/EV/MOBIL/DIGER; yerel/özel/geçersiz → None (yer bilgisi yok)."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return None
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    for name, nets in (("EV", ayar.ev), ("OKUL", ayar.okul), ("MOBIL", ayar.mobil)):
        if any(a in n for n in nets if n.version == a.version):
            return name
    return "DIGER" if a.is_global else None


# ---- kaynak okuma (testler satırları doğrudan verir) -------------------------------------------------------

def parse_ssh(records) -> list[tuple[dt.datetime, str, str]]:
    """journalctl -o json kayıtları (dict) → [(yerel zaman, kullanıcı, ip)] (yalnız Accepted)."""
    out = []
    for r in records:
        m = SSH_RE.match(r.get("MESSAGE") or "")
        if not m:
            continue
        try:
            t = dt.datetime.fromtimestamp(int(r["__REALTIME_TIMESTAMP"]) / 1e6, DEFAULT_TZ)
        except (KeyError, ValueError):
            continue
        out.append((t, m.group(1), m.group(2)))
    return out


def journal_ssh(since: dt.date | None = None) -> tuple[list, dt.datetime | None]:
    """sshd kabul satırları + journal'ın ilk kaydının zamanı (kapsam başlangıcı)."""
    cmd = ["journalctl", "_COMM=sshd", "_COMM=sshd-session", "-g", "^Accepted ", "-o", "json", "--no-pager", "-q",
           "--output-fields=MESSAGE,__REALTIME_TIMESTAMP"]
    if since:
        cmd += ["--since", since.isoformat()]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode not in (0, 1):  # 1 = eşleşme yok
        raise RuntimeError(f"journalctl rc={p.returncode}: {p.stderr.strip()[:200]}")
    recs = []
    for line in p.stdout.splitlines():
        try:
            recs.append(json.loads(line))
        except ValueError:
            continue
    with subprocess.Popen(["journalctl", "-o", "json", "--no-pager", "-q", "--output-fields=__REALTIME_TIMESTAMP"],
                          stdout=subprocess.PIPE, text=True) as pr:
        line = pr.stdout.readline()
        pr.kill()
    try:
        first = dt.datetime.fromtimestamp(int(json.loads(line)["__REALTIME_TIMESTAMP"]) / 1e6, DEFAULT_TZ)
    except (ValueError, KeyError):
        first = None
    return parse_ssh(recs), first


def parse_nginx(lines) -> tuple[list[tuple[dt.datetime, str, str, str]], int]:
    """combined log satırları → [(yerel zaman, ip, basic-auth kullanıcı, UA)], okunamayan sayısı."""
    out, bad = [], 0
    for line in lines:
        m = NGINX_RE.match(line)
        if m:
            ip, user, ts, ua = m.groups()
        elif mv := VIDEO_RE.match(line):
            ip, ts, ua, cf = mv.groups()
            ip, user = (cf if cf and cf != "-" else ip), "-"
        else:
            if line.strip():
                bad += 1
            continue
        try:
            t = dt.datetime.strptime(ts, "%d/%b/%Y:%H:%M:%S %z").astimezone(DEFAULT_TZ)
        except ValueError:
            bad += 1
            continue
        out.append((t, ip, user, ua))
    return out, bad


def nginx_files(d: Path | None = None) -> list[Path]:
    d = d or NGINX_DIR
    fs = {Path(p) for g in NGINX_GLOBS for p in glob.glob(str(d / g))}
    return sorted(p for p in fs if p.is_file() and "error" not in p.name)


def read_nginx(d: Path | None = None) -> tuple[list, int, dt.datetime | None]:
    """Tüm erişim logları okunur. Kapsam başlangıcı yalnız ana `access.log*` ailesinin en eski satırı: Tuna
    trafiğinin neredeyse hepsi orada; az trafikli vhost logları aylarca eskiye gider, kapsam sanılmasın."""
    recs, bad, first = [], 0, None
    for p in nginx_files(d):
        op = gzip.open if p.suffix == ".gz" else open
        try:
            with op(p, "rt", encoding="utf-8", errors="replace") as f:
                r, b = parse_nginx(f)
        except (OSError, EOFError):
            bad += 1
            continue
        recs += r
        bad += b
        if p.name.startswith("access.log") and r:
            t0 = min(t for t, *_ in r)
            first = t0 if first is None else min(first, t0)
    return recs, bad, first


# ---- sayım ------------------------------------------------------------------------------------------------

def nginx_device(ua: str, ayar: Ayar) -> str | None:
    if ayar.iphone_ua.search(ua):
        return "iphone-nginx"
    if "HeadlessChrome" not in ua and ayar.laptop_ua.search(ua):
        return "laptop-nginx"
    return None


def count(ssh, nginx, ayar: Ayar) -> tuple[Counter, dict]:
    """→ ({(tarih, saat, cihaz, sınıf): istek}, {tarih: Counter(istatistik)})"""
    c: Counter = Counter()
    st: dict[str, Counter] = {}

    def s(d):
        return st.setdefault(d, Counter())
    for t, user, ip in ssh:
        d = t.date().isoformat()
        s(d)["ssh_kabul"] += 1
        if user not in ayar.ssh_kullanici:
            s(d)["ssh_baska_kullanici"] += 1
            continue
        k = sinif(ip, ayar)
        if k is None:
            s(d)["ssh_yerel"] += 1
            continue
        c[(d, t.hour, "laptop-ssh", k)] += 1
    for t, ip, user, ua in nginx:
        d = t.date().isoformat()
        s(d)["nginx_satir"] += 1
        dev = nginx_device(ua, ayar)
        if dev is None:
            continue
        k = sinif(ip, ayar)
        if k is None:
            s(d)["nginx_yerel"] += 1
            continue
        if dev == "laptop-nginx" and k == "EV":
            s(d)["laptop_nginx_ev_atlanan"] += 1  # sunucunun kendi trafiğiyle ayırt edilemez
            continue
        if k not in ("EV", "OKUL") and user not in ayar.web_kullanici:
            s(d)["nginx_kimliksiz_atlanan"] += 1
            continue
        c[(d, t.hour, dev, k)] += 1
    for t, ip, user, ua in nginx:  # iOS güncellenince iphone_ua tutmaz: EV/OKUL'dan gelen başka iOS sürümleri
        if IOS_RE.search(ua) and not ayar.iphone_ua.search(ua) and sinif(ip, ayar) in ("EV", "OKUL"):
            s(t.date().isoformat())["iphone_diger_surum"] += 1
    return c, st


def _kapsam(first: dt.datetime | None, day: dt.date) -> str:
    if first is None:
        return "yok"
    start = dt.datetime.combine(day, dt.time(), DEFAULT_TZ)
    if first <= start:
        return "tam"
    return "kismi" if first < start + dt.timedelta(days=1) else "yok"


# ---- yazım ------------------------------------------------------------------------------------------------

def existing_days(root: Path) -> set[str]:
    """Var olan gün klasörleri (.tamam'lı ya da değil: hiçbirinin üstüne yazılmaz)."""
    return {p.name for p in root.iterdir() if p.is_dir() and DAY_RE.match(p.name)} if root.is_dir() else set()


def _write(p: Path, b: bytes) -> None:
    with open(p, "xb") as f:  # x: asla üzerine yazma
        f.write(b)
        f.flush()
        os.fsync(f.fileno())


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_day(root: Path, day: str, rows: list[tuple], manifest: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".{day}.yaziliyor-{os.getpid()}"
    tmp.mkdir()
    body = "tarih\tsaat\tcihaz\tsinif\tistek\n" + "".join(f"{day}\t{h:02d}\t{dev}\t{k}\t{n}\n" for h, dev, k, n in rows)
    _write(tmp / "saatlik.tsv", body.encode())
    _write(tmp / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1).encode())
    _fsync_dir(tmp)
    final = root / day
    os.rename(tmp, final)  # final yoksa atomik; varsa OSError (üzerine yazılmaz)
    _write(final / DONE, b"")
    _fsync_dir(final)
    _fsync_dir(root)
    return final


def collect(ssh, ssh_first, nginx, nginx_bad, nginx_first, ayar: Ayar, *, root: Path | None = None,
            today: dt.date | None = None, dry_run: bool = False) -> dict:
    """Bugünden önceki, ham kopyası olmayan ve en az bir kaynağın kapsadığı günleri yaz. Döner: sayımlar."""
    root = root or raw_dir()
    today = today or dt.datetime.now(DEFAULT_TZ).date()
    c, st = count(ssh, nginx, ayar)
    firsts = [f for f in (ssh_first, nginx_first) if f is not None]
    have = existing_days(root)
    partial = len(list(root.glob(".*.yaziliyor-*"))) if root.is_dir() else 0
    out = {"yazilan": [], "zaten_var": 0, "yarim_klasor": partial, "nginx_okunamayan": nginx_bad}
    if not firsts:
        return out
    day = min(firsts).date()
    while day < today:
        d = day.isoformat()
        day += dt.timedelta(days=1)
        if d in have:
            out["zaten_var"] += 1
            continue
        dd = dt.date.fromisoformat(d)
        rows = sorted((h, dev, k, n) for (dx, h, dev, k), n in c.items() if dx == d)
        m = {"tarih": d, "kapsam": {"ssh": _kapsam(ssh_first, dd), "nginx": _kapsam(nginx_first, dd)},
             "satir": len(rows), "istek": {dev: sum(n for _, dv, _, n in rows if dv == dev) for dev in CIHAZLAR},
             "sinif": {k: sum(n for _, _, kk, n in rows if kk == k) for k in SINIFLAR},
             "sayac": dict(sorted(st.get(d, Counter()).items())), "ayar": ayar.surum(),
             "alindi": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if not dry_run:
            write_day(root, d, rows, m)
        out["yazilan"].append({k: m[k] for k in ("tarih", "kapsam", "satir", "istek")})
    return out


def _lock():
    p = db.data_dir() / "processed" / "konum-ip" / ".cek.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="yalnız say, hiçbir şey yazma")
    args = ap.parse_args(argv)
    try:
        ayar = load_config()
    except ValueError as e:
        print(json.dumps({"hata": str(e)}, ensure_ascii=False))
        return 1
    lk = None if args.dry_run else _lock()  # noqa: F841
    ssh, ssh_first = journal_ssh()
    nginx, bad, nginx_first = read_nginx()
    print(json.dumps(collect(ssh, ssh_first, nginx, bad, nginx_first, ayar, dry_run=args.dry_run),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
