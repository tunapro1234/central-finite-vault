"""Tazelik denetimi: kaynak başına son ham veri + DB'deki son olay; eşik aşılırsa bp msg cfv-main.

Eşikler (server-cfv, 2026-11-10/12): foto indirici son başarılı tur > 36 sa ya da son tur giriş/hata → hemen;
iCloud'da en yeni çekim > 5 gün (telefon senkronu; indirici sağlamken), takvim > 1 gün, gmail > 2 gün, iPhone yedeği > 8 gün;
ham veride olup DB'ye girmemiş öğe > 1 gün (ingest bozuk). Çekimin kendi hatası (token, ağ) gsync-check / icloud
kontrol'ün işi; burası "ham veri geldi mi, DB'ye girdi mi"ye bakar.
Aynı sorun tekrar ederse ilk gün + 3 günde bir hatırlatılır (data/logs/akis-uyari.json).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

from cfv import db
from cfv.ingest import DONE_MARK, iphone_extract, snapshot_date

from akis import sayim

DAY = dt.timedelta(days=1)
HOUR = dt.timedelta(hours=1)
LIMITS = {"wa-kopru": 1 * DAY, "foto": 5 * DAY, "foto-indirici": 36 * HOUR, "takvim": 1 * DAY, "gmail": 2 * DAY, "iphone": 8 * DAY,
          "worktrack": 3 * DAY, "github": 6 * HOUR}
WORKTRACK_BOZUK = 0.01
LAG = 1 * DAY
REMIND = 3 * DAY
BACKUP_DIR_MAX = 20 * 2**30      # processed/yedek + photos/yedek-gunluk toplamı
DISK_FREE_MIN = 100 * 2**30      # depo1 boş alan
WAL_MAX = 1 * 2**30              # canlı cfv.sqlite-wal
FOTO_DURUM = Path(os.environ.get("CFV_FOTO_DURUM", "/mnt/depo1/foto/_durum/gunluk.tsv"))


def _t(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip().replace(" ", "T")
    if len(s) == 10:
        s += "T00:00:00"
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:  # gunluk.tsv yerel saat (Europe/Istanbul, sunucu saati)
        t = t.astimezone()
    return t.astimezone(dt.timezone.utc)


def _d(t: dt.datetime | None) -> str:
    """yerel (sunucu saati, Europe/Istanbul) gün"""
    return t.astimezone().strftime("%Y-%m-%d") if t else "-"


def _json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _age(now, t):
    return None if t is None else now - t


def _fmt_age(d: dt.timedelta | None) -> str:
    if d is None:
        return "yok"
    h = d.total_seconds() / 3600
    return f"{h:.0f} sa" if h < 48 else f"{h / 24:.1f} gün"


def _dir_size(*ds: Path) -> int:
    n = 0
    for d in ds:
        for dp, _, fs in os.walk(d):
            for f in fs:
                try:
                    n += os.lstat(os.path.join(dp, f)).st_size
                except OSError:
                    pass
    return n


def _last_line_ts(p: Path) -> dt.datetime | None:
    """jsonl'in son tam satırının 'ts'i (sondan okur; dosya büyük olabilir)."""
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            f.seek(max(0, end - 65536))
            lines = f.read().split(b"\n")
    except OSError:
        return None
    for raw in reversed(lines[1:] if len(lines) > 1 else lines):
        try:
            return _t(json.loads(raw).get("ts"))
        except (ValueError, AttributeError):
            continue
    return None


def evaluate(cfv_db: Path | None = None, now: dt.datetime | None = None) -> dict:
    """Döner: {'kaynaklar': {ad: {...}}, 'sorunlar': [(anahtar, metin)]} — yazmaz, mesaj atmaz."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cfv_db = cfv_db or db.default_db_path()
    data = db.data_dir()
    last = sayim.last_events(cfv_db, now)
    srcs = {k: (rp, snap, imp) for k, rp, snap, imp in sayim.sources(cfv_db)}
    out, problems = {}, []

    # --- foto: icloud kontrolünün günlük satırı (son 'tamam' tur + en yeni çekim)
    rows = []
    if FOTO_DURUM.exists():
        lines = FOTO_DURUM.read_text().splitlines()
        hdr = lines[0].split("\t") if lines else []
        rows = [dict(zip(hdr, line.split("\t"))) for line in lines[1:]]
    ok = [r for r in rows if r.get("sonuc") == "tamam"]
    fetched = _t(ok[-1]["zaman"]) if ok else None
    newest = _t(ok[-1].get("en_yeni_cekim")) if ok else None
    last_run = rows[-1] if rows else {}
    db_last = _t(last.get("iphone-photos"))
    out["foto"] = {"son_cekim_turu": fetched, "son_tur_sonucu": last_run.get("sonuc"), "ham_en_yeni": newest,
                   "db_son_olay": db_last}
    # 1) indirici düştü mü (sunucu sorunu → hemen): son tur giriş/hata ya da başarılı tur 36 sa'ten eski
    downloader_ok = True
    if last_run.get("sonuc") == "giris-gerekiyor":
        downloader_ok = False
        problems.append(("foto-oturum", f"foto: iCloud oturumu geçersiz (son tur {last_run.get('zaman')}) — "
                                        "Tuna'nın giris.sh ile yeniden girmesi gerek"))
    elif last_run.get("sonuc") not in (None, "tamam", "atlandi"):
        downloader_ok = False
        problems.append(("foto-indirici-hata", f"foto: indiricinin son turu başarısız ({last_run.get('sonuc')}, "
                                               f"{last_run.get('zaman')})"))
    if _age(now, fetched) is None or _age(now, fetched) > LIMITS["foto-indirici"]:
        downloader_ok = False
        problems.append(("foto-cekim", f"foto: indiricinin son başarılı turu {_fmt_age(_age(now, fetched))} önce "
                                       "(indirici çalışmıyor)"))
    # 2) indirici sağlam ama iCloud'da yeni foto yok → telefon tarafı; 2 gün fotosuz olağan, eşik 5 gün
    if downloader_ok and newest and (now.astimezone().date() - newest.astimezone().date()) > LIMITS["foto"]:
        problems.append(("foto-yeni", f"foto: iCloud'da {_d(newest)} sonrası çekilmiş foto yok (indirici çalışıyor, "
                                      "oturum geçerli) — telefonda iCloud Fotoğraflar senkronunu kontrol et"))
    if newest and (db_last is None or db_last < newest - LAG):
        problems.append(("foto-db", f"foto: arşivde {_d(newest)} var, DB'deki son foto "
                                    f"{_d(db_last)}" if db_last else "foto: DB'de foto yok"))

    # --- takvim (google): state.json last_ok + events.json fetched_at ↔ DB snapshot
    st = _json(data / "raw" / "google-calendar" / "state.json")
    last_ok = _t(st.get("last_ok"))
    snap_db = _t(srcs.get("calendar-google", (None, None, None))[1])
    out["takvim"] = {"son_cekim": last_ok, "db_snapshot": snap_db, "db_son_olay": _t(last.get("calendar-google"))}
    if _age(now, last_ok) is None or _age(now, last_ok) > LIMITS["takvim"]:
        problems.append(("takvim-cekim", f"takvim: son başarılı çekim {_fmt_age(_age(now, last_ok))} önce"))
    if last_ok and (snap_db is None or snap_db < last_ok - LAG):
        problems.append(("takvim-db", f"takvim: ham {last_ok:%Y-%m-%d %H:%M}Z, DB'deki çekim "
                                      f"{snap_db:%Y-%m-%d %H:%M}Z" if snap_db else "takvim: DB'de yok"))

    # --- gmail: hesap başına last_fetch + ham en yeni mail ↔ DB son mail
    gm = {}
    newest_mail = None
    for st_p in sorted((data / "raw" / "gmail").glob("*/state.json")):
        acct = st_p.parent.name
        s = _json(st_p)
        lf = _t(s.get("last_fetch"))
        gm["…" + acct.split("@")[0][-2:]] = lf  # hesap adı log'a tam yazılmaz
        if _age(now, lf) is None or _age(now, lf) > LIMITS["gmail"]:
            problems.append((f"gmail-cekim-{acct}", f"gmail (…{acct.split('@')[0][-2:]}): son çekim "
                                                    f"{_fmt_age(_age(now, lf))} önce"))
        m = st_p.parent / "messages.jsonl"
        if m.exists():
            with open(m) as f:
                for line in f:
                    try:
                        t = _t(json.loads(line).get("time"))
                    except (ValueError, AttributeError):
                        continue
                    if t and t <= now and (newest_mail is None or t > newest_mail):
                        newest_mail = t
    db_mail = _t(last.get("gmail"))
    out["gmail"] = {"son_cekim": gm, "ham_en_yeni": newest_mail, "db_son_olay": db_mail}
    if newest_mail and now - newest_mail > LIMITS["gmail"]:
        problems.append(("gmail-yeni", f"gmail: en yeni mail {_fmt_age(now - newest_mail)} önce"))
    if newest_mail and (db_mail is None or db_mail < newest_mail - LAG):
        problems.append(("gmail-db", f"gmail: ham {_d(newest_mail)}, DB {_d(db_mail)}"
                                     if db_mail else "gmail: DB'de mail yok"))

    # --- iPhone yedeği: en yeni .tamam'lı extract; işaretli ilk yedek gelene kadar "bekleniyor"
    ext = iphone_extract()
    marked = (ext / DONE_MARK).exists()
    ext_t = _t(snapshot_date(ext)) if ext.exists() else None
    out["iphone"] = {"extract": ext.name, "tarih": ext_t, "durum": "otomatik" if marked else "bekleniyor (elle yedek)",
                     "db": {k: srcs.get(k, (None, None, None))[1]
                            for k in ("apple-notes", "whatsapp", "zepp", "calendar-ios")}}
    if marked and (ext_t is None or now - ext_t > LIMITS["iphone"] + DAY):
        problems.append(("iphone-yedek", f"iPhone yedeği: en yeni {ext.name} (> 8 gün)"))
    if marked:
        stale = [k for k, snap in out["iphone"]["db"].items() if snap and snap < snapshot_date(ext)]
        if stale:
            problems.append(("iphone-db", f"iPhone: {ext.name} var ama DB'de eski snapshot: {', '.join(stale)}"))

    # --- WhatsApp köprüsü: store'un son satırı (köprü servisi bp daemon'un, server-whatsapp'ın; yalnız haber)
    from cfv.sources import whatsapp_kopru
    wa_last = _last_line_ts(whatsapp_kopru.STORE)
    out["wa_kopru"] = {"store_son": wa_last, "db_son_olay": _t(last.get("whatsapp-kopru"))}
    if _age(now, wa_last) is None or _age(now, wa_last) > LIMITS["wa-kopru"]:
        problems.append(("wa-kopru", f"WhatsApp köprüsü: store'un son mesajı {_fmt_age(_age(now, wa_last))} önce "
                                     "(köprü düşmüş olabilir — server-whatsapp'a bakılsın; cfv yalnız okur)"))

    # --- worktrack: kaynak (/srv/worktrack, laptop rsync; salt-okur) ↔ ham kopya manifest'leri ↔ DB.
    # İlk ham kopya alınana kadar (raw/worktrack yok) denetlenmez.
    if (data / "raw" / "worktrack").is_dir():
        out["worktrack"], wp = _worktrack(data / "raw" / "worktrack", _t(last.get("worktrack")), now)
        problems += wp

    # --- github: saatlik cfv-github-sync; akış başına son başarılı koşu + bekleyen ingest. İlk koşuya kadar denetlenmez.
    gh_state = data / "raw" / "github" / "state.json"
    if gh_state.exists():
        s = _json(gh_state)
        ok = {k: _t(v) for k, v in (s.get("last_ok") or {}).items()}
        out["github"] = {"son_cekim": ok, "son_ingest": _t(s.get("last_ingest")), "db_son_olay": _t(last.get("github")),
                         "bekleyen_ingest": bool(s.get("ingest_pending"))}
        for k, t in ok.items():
            if _age(now, t) is None or _age(now, t) > LIMITS["github"]:
                problems.append((f"github-{k}", f"github ({k}): son başarılı çekim {_fmt_age(_age(now, t))} önce"))
        si = _t(s.get("last_ingest"))
        if s.get("ingest_pending") and (si is None or now - si > LIMITS["github"]):
            problems.append(("github-db", "github: ham veri DB'ye işlenmeyi bekliyor (> 6 saat)"))

    # --- konum-ip: sshd/nginx logu → raw/konum-ip/<gün>/ (loglar ~2 haftada döner; kaçan gün geri gelmez)
    out["konum_ip"], kp = _konum_ip(data / "raw" / "konum-ip", now)
    problems += kp

    # --- yer: yedek klasörleri ve depo1 boşluğu
    bsize = _dir_size(data / "processed" / "yedek", data / "processed" / "photos" / "yedek-gunluk")
    free = shutil.disk_usage(data.resolve()).free
    out["yer"] = {"yedek_bayt": bsize, "bos_bayt": free}
    if bsize > BACKUP_DIR_MAX:
        problems.append(("yer-yedek", f"yedekler {bsize / 2**30:.1f} GB (> 20 GB); otomatik silme yok, karar gerek"))
    if free < DISK_FREE_MIN:
        problems.append(("yer-disk", f"depo1 boş alan {free / 2**30:.0f} GB (< 100 GB)"))
    wal = cfv_db.with_name(cfv_db.name + "-wal")
    out["yer"]["wal_bayt"] = wal.stat().st_size if wal.exists() else 0
    if out["yer"]["wal_bayt"] > WAL_MAX:            # her yayından sonra TRUNCATE checkpoint yapılır → büyük kalmamalı
        problems.append(("wal-buyuk", f"cfv.sqlite-wal {out['yer']['wal_bayt'] / 2**30:.1f} GB (> 1 GB): checkpoint "
                                      "tamamlanmıyor — canlıyı uzun süre açık tutan okuyucu var mı?"))
    return {"kaynaklar": out, "sorunlar": problems}


def _worktrack(root: Path, db_last: dt.datetime | None, now: dt.datetime) -> tuple[dict, list]:
    from cfv import worktrack_cek as wc

    def ts(x):
        return dt.datetime.fromtimestamp(x, dt.timezone.utc) if x else None

    man: dict[str, dict] = {}
    for sd in wc.snapshots(root):
        for hd in sd.iterdir():
            m = _json(hd / "manifest.json") if hd.is_dir() else {}
            if m:
                man[hd.name] = m
    problems = []
    raw_new = max((ts(m.get("en_yeni_start")) for m in man.values() if m.get("en_yeni_start")), default=None)
    src = {}
    for h in wc.hosts():
        try:
            src[h] = ts((wc.SRC_ROOT / h / wc.ACTIVITY).stat().st_mtime)
        except OSError:
            continue
    for h, sm in src.items():
        km = ts(man.get(h, {}).get("kaynak_mtime"))
        if km is None or sm - km > DAY:
            problems.append((f"worktrack-cekim-{h}", f"worktrack ({h}): kaynak {_d(sm)} güncellenmiş, ham kopya "
                                                    f"{_d(km)} — cfv-worktrack-cek çalışmıyor"))
    for h, m in man.items():
        if m.get("yeniden_yazim"):
            problems.append((f"worktrack-yeniden-{h}", f"worktrack ({h}): laptop activity.jsonl'ı baştan yazmış "
                                                      f"({m.get('kaynakta_olmayan', 0)} satır artık kaynakta yok, ham "
                                                      "kopyada duruyor); o gün tam kopya alındı"))
        n = m.get("kaynak_satir") or 0
        if n and (m.get("bozuk") or 0) / n > WORKTRACK_BOZUK:
            problems.append((f"worktrack-bozuk-{h}", f"worktrack ({h}): bozuk satır {m.get('bozuk')}/{n} (> %1)"))
    if raw_new and (db_last is None or db_last < raw_new - LAG):
        problems.append(("worktrack-db", f"worktrack: ham {_d(raw_new)}, DB {_d(db_last)}" if db_last
                         else "worktrack: ham kopya var, DB'de olay yok"))
    if raw_new and now - raw_new > LIMITS["worktrack"]:
        problems.append(("worktrack-eski", f"bilgi: worktrack'te son PC kullanımı {_fmt_age(now - raw_new)} önce "
                                          "(laptop kullanılmıyor ya da laptop sync'i durmuş olabilir)"))
    return {"ham_en_yeni": raw_new, "kaynak": src, "db_son_olay": db_last}, problems


KONUM_IP_GECIKME = 2      # gün: dünün kopyası 05:07'de alınır; bir kaçak gün ertesi tura telafi edilir
KONUM_IP_IPHONE_MIN = 20  # son 3 günde EV/OKUL'dan bu kadar başka-iOS isteği varken iphone-nginx 0 → UA eskidi


def _konum_ip(root: Path, now: dt.datetime) -> tuple[dict, list]:
    """Son .tamam'lı gün + iPhone UA kuralının hâlâ tuttuğu. İlk çekimden önce (klasör yok) denetlenmez."""
    from cfv import konum_ip_cek as kc
    if not root.is_dir():
        return {}, []
    days = sorted(p.name for p in root.iterdir() if p.is_dir() and kc.DAY_RE.match(p.name) and (p / kc.DONE).exists())
    if not days:
        return {}, []
    today = now.astimezone(kc.DEFAULT_TZ).date()
    newest = dt.date.fromisoformat(days[-1])
    problems = []
    if (today - newest).days > KONUM_IP_GECIKME:
        problems.append(("konum-ip-cekim", f"konum-ip: son gün {newest} ({(today - newest).days} gün önce) — "
                                           "cfv-konum-ip-cek çalışmıyor; loglar ~14 günde döner"))
    son = [_json(root / d / "manifest.json") for d in days[-3:]]
    iph = sum((m.get("istek") or {}).get("iphone-nginx", 0) for m in son)
    diger = sum((m.get("sayac") or {}).get("iphone_diger_surum", 0) for m in son)
    if iph == 0 and diger >= KONUM_IP_IPHONE_MIN:
        problems.append(("konum-ip-iphone", f"konum-ip: son 3 günde iPhone isteği 0, başka iOS sürümü {diger} — "
                                            "iOS güncellenmiş olabilir: data/config/konum-ip.json iphone_ua"))
    return {"son_gun": newest.isoformat(), "gun": len(days)}, problems


# --- uyarı ---------------------------------------------------------------------------------------------

def state_path() -> Path:
    return db.data_dir() / "logs" / "akis-uyari.json"


def due(problems: list[tuple[str, str]], now: dt.datetime | None = None, *, save: bool = True) -> list[str]:
    """Bugün gönderilecek sorunlar: yeni çıkanlar + son hatırlatmadan 3 gün geçenler. Düzelenler durumdan düşer."""
    now = now or dt.datetime.now(dt.timezone.utc)
    st = _json(state_path())
    new_st, send = {}, []
    for key, text in problems:
        prev = st.get(key)
        sent = _t(prev["son_gonderim"]) if prev else None
        if sent is None or now - sent >= REMIND - dt.timedelta(hours=2):
            send.append(text)
            sent = now
        new_st[key] = {"ilk": prev["ilk"] if prev else now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "son_gonderim": sent.strftime("%Y-%m-%dT%H:%M:%SZ"), "metin": text}
    if save:
        p = state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.yeni")
        tmp.write_text(json.dumps(new_st, ensure_ascii=False, indent=1))
        tmp.replace(p)
    return send


def alert(msg: str, *, title: str = "cfv gece turu") -> bool:
    """bp msg cfv-main; olmazsa journal + laptop-notify. bp gönderdiyse True."""
    msg = msg[:1500]
    try:
        sent = subprocess.run(["bp", "msg", "cfv-main", msg], check=False, capture_output=True,
                              timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        sent = False
    if not sent:
        subprocess.run(["logger", "-t", "cfv-akis", msg], check=False)
        subprocess.run(["laptop-notify", title, msg[:400], "normal"], check=False, capture_output=True)
    return sent


def report(ev: dict) -> str:
    """İnsan okunur kısa durum (cfv status için)."""
    k = ev["kaynaklar"]
    now = dt.datetime.now(dt.timezone.utc)

    def a(t):
        return _fmt_age(_age(now, t)) if isinstance(t, dt.datetime) else "yok"

    lines = [
        f"foto     çekim turu {a(k['foto']['son_cekim_turu'])} önce · arşiv en yeni "
        f"{_d(k['foto']['ham_en_yeni'])} · DB son foto {a(k['foto']['db_son_olay'])} önce"
        if k["foto"]["ham_en_yeni"] else f"foto     çekim durumu okunamadı ({FOTO_DURUM})",
        f"takvim   çekim {a(k['takvim']['son_cekim'])} önce · DB'deki çekim {a(k['takvim']['db_snapshot'])} önce",
        f"gmail    çekim " + ", ".join(f"{h} {a(t)}" for h, t in k["gmail"]["son_cekim"].items())
        + f" önce · ham en yeni {a(k['gmail']['ham_en_yeni'])} · DB en yeni {a(k['gmail']['db_son_olay'])} önce",
        f"wa-köprü store son mesaj {a(k['wa_kopru']['store_son'])} önce · DB son "
        + (f"{a(k['wa_kopru']['db_son_olay'])} önce" if k["wa_kopru"]["db_son_olay"] else "henüz yok"),
        f"iphone   {k['iphone']['extract']} ({k['iphone']['durum']}, {a(k['iphone']['tarih'])} önce)",
        (f"worktrack ham en yeni {a(k['worktrack']['ham_en_yeni'])} önce · DB son {a(k['worktrack']['db_son_olay'])} önce"
         if "worktrack" in k else "worktrack henüz ham kopya yok"),
        (f"github   çekim " + ", ".join(f"{h} {a(t)}" for h, t in k["github"]["son_cekim"].items())
         + f" önce · DB son commit {a(k['github']['db_son_olay'])} önce" if "github" in k else "github henüz çekim yok"),
        (f"konum-ip son gün {k['konum_ip']['son_gun']} ({k['konum_ip']['gun']} gün)" if k.get("konum_ip")
         else "konum-ip henüz kopya yok"),
        f"yer      yedekler {k['yer']['yedek_bayt'] / 2**30:.2f} GB · depo1 boş {k['yer']['bos_bayt'] / 2**30:.0f} GB"
        f" · wal {k['yer'].get('wal_bayt', 0) / 2**20:.0f} MB",
    ]
    if ev["sorunlar"]:
        lines.append("SORUN:  " + "\n        ".join(t for _, t in ev["sorunlar"]))
    else:
        lines.append("sorun yok")
    return "\n".join(lines)
