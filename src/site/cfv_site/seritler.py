"""/zaman nabız şeritleri (RAPOR /srv/cfv/arayuz/zaman §0 madde 2, yol haritası adım 1): eksenin altında 6 ince ısı
şeridi — mesaj · foto · takvim · odak · video · yer · kod. /api/lanes?from&to&step → kova × sinyal.

Kaynaklar (salt okunur, yalnız sayı):
    mesaj, foto, takvim   Store.density (sağlık süzgeçli ve [wt]'siz; kişi/başlık yok)
    odak                  hakem.odak_oku (verim gunluk-verim.tsv + worktrack gunluk.tsv): gün → odak dk
    video                 worktrack kategori_gunluk.tsv, YALNIZ kategori = video satırları: gün → dk
                          + HackerTune (cfv-main, 11 Ara) oturumlar.tsv kategori=video on_plan_dk (yoksa izlenen − arka_plan;
                          telefon + PC). HT'nin PC sekmesi worktrack'te web-diger'e düşer → çift sayım yok.
    ders                  (şerit değil, ipucu) HackerTune kategori=video-ders ön plan dk. Odak şeridine KATILMAZ
                          (odak = hakem odağı; hedef seri kırılmasın).
    kota                  HackerTune gunluk.tsv rejim "yt-kota" günleri (2026-12-13+ ev DNS YouTube kotası ≈15 dk/gün):
                          video düşüşü kullanım düşüşü değil. Başlık/kanal hiçbir dosyada yok.
    yer                   konum/gunler.tsv, YALNIZ tarih + karar (OKUL/EV/DIŞARI; BELİRSİZ yazılmaz)
    kod                   cfv.sqlite event.kind='commit' sayısı (cfv-github); kod_ayrim = tag insan/agent sayısı.
                          Commit başlığı/repo adı (gizli repo olabilir) okunmaz, dışarı çıkmaz.
Sağlık verisi yok (uyku/kilo/kalori şeridi açılmaz). Sentetik kipte gerçek dosya okunmaz; tohumlu örnek üretilir.
"kaynak": her şeridin ilk kayıt günü; istemci öncesini "kayıt yok" diye tarar.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import random
import threading
from pathlib import Path

SERITLER = ("mesaj", "foto", "takvim", "odak", "video", "yer", "kod")
YER = {"OKUL": "okul", "EV": "ev", "DIŞARI": "disari", "DISARI": "disari"}
_DENS = {"mesaj": "whatsapp", "foto": "photo", "takvim": "calendar", "kod": "commit"}

_kilit = threading.Lock()
_onbellek: dict = {}


def _tsv(p: Path, sutunlar: tuple[str, ...]) -> list[dict]:
    if not p.is_file():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        return [{k: r.get(k) for k in sutunlar} for r in csv.DictReader(f, delimiter="\t")]


def _f(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _imza(*ps: Path) -> tuple:
    out = []
    for p in ps:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p),))
    return tuple(out)


def _ht_dir() -> Path:
    from cfv import db
    return db.data_dir() / "processed" / "hackertune"


def _yollar() -> tuple[Path, Path, Path, Path]:
    from cfv import db
    from cfv_site import gelecek as gl
    wt = db.data_dir() / "processed" / "worktrack"
    konum = Path(os.environ.get("CFV_KONUM", "/srv/cfv/konum"))
    return gl.verim_dir() / "gunluk-verim.tsv", wt / "gunluk.tsv", wt / "kategori_gunluk.tsv", konum / "gunler.tsv"


def gunluk_gercek() -> dict[str, dict[str, object]]:
    """Gün → {"odak": dk, "video": dk, "ders": dk, "kota": 1, "yer": "okul"|"ev"|"disari"}. Dosya imzasıyla önbellekli."""
    from cfv import hakem
    verim, wt, kat, kon = _yollar()
    ht = _ht_dir()
    imza = _imza(verim, wt, kat, kon, ht / "oturumlar.tsv", ht / "gunluk.tsv")
    with _kilit:
        if _onbellek.get("imza") == imza:
            return _onbellek["gun"]
    gun: dict[str, dict[str, object]] = {}
    odak, _ = hakem.odak_oku(verim, wt)
    for g, v in odak.items():
        gun.setdefault(g, {})["odak"] = round(v)
    for r in _tsv(kat, ("gun", "kategori", "dk")):
        if r["kategori"] == "video" and r["gun"] and (v := _f(r["dk"])) is not None:
            gun.setdefault(r["gun"], {})["video"] = round(v)
    ht_dk: dict[tuple[str, str], float] = {}
    for r in _tsv(ht / "oturumlar.tsv", ("gun", "izlenen_dk", "arka_plan_dk", "kategori", "on_plan_dk")):
        k = {"video": "video", "video-ders": "ders"}.get(r["kategori"] or "")
        if not (k and r["gun"]):
            continue
        v = _f(r["on_plan_dk"])          # ekranda oynayan (1eead18); eski dosyada yoksa izlenen − arka plan
        if v is None and (iz := _f(r["izlenen_dk"])) is not None:
            v = max(0.0, iz - (_f(r["arka_plan_dk"]) or 0.0))
        if v is not None:
            ht_dk[(r["gun"], k)] = ht_dk.get((r["gun"], k), 0.0) + v
    for (g, k), v in ht_dk.items():
        if round(v):
            x = gun.setdefault(g, {})
            x[k] = x.get(k, 0) + round(v)
    for r in _tsv(ht / "gunluk.tsv", ("gun", "rejim")):
        if r["gun"] and "yt-kota" in (r["rejim"] or "").split(","):
            gun.setdefault(r["gun"], {})["kota"] = 1
    for r in _tsv(kon, ("tarih", "karar")):
        if r["tarih"] and (y := YER.get((r["karar"] or "").strip())):
            gun.setdefault(r["tarih"], {})["yer"] = y
    with _kilit:
        _onbellek.update(imza=imza, gun=gun)
    return gun


def gunluk_sentetik(ilk: str, son: str) -> dict[str, dict[str, object]]:
    """Örnek veri: PC izleri son 120 günde, yer son 300 günde (gerçek kaynakların sonradan başlaması gibi)."""
    a, b = dt.date.fromisoformat(ilk), dt.date.fromisoformat(son)
    gun: dict[str, dict[str, object]] = {}
    g = max(a, b - dt.timedelta(days=300))
    while g <= b:
        r = random.Random(f"serit-{g.isoformat()}")
        hs = g.weekday() >= 5
        x: dict[str, object] = {}
        u = r.random()
        x["yer"] = None if u < 0.1 else ("ev" if u < 0.7 else "disari") if hs else \
            ("okul" if u < 0.62 else "ev" if u < 0.9 else "disari")
        if x["yer"] is None:
            del x["yer"]
        if g > b - dt.timedelta(days=120):
            x["odak"] = round(max(0.0, r.gauss(150 if hs else 260, 90)))
            x["video"] = round(max(0.0, r.gauss(70 if hs else 40, 30)))
        rd = random.Random(f"ders-{g.isoformat()}")      # ayrı tohum: öteki örnek değerler değişmesin
        if g > b - dt.timedelta(days=40) and rd.random() < 0.35:
            x["ders"] = round(rd.uniform(10, 60))
        if g > b - dt.timedelta(days=3):
            x["kota"] = 1
        gun[g.isoformat()] = x
        g += dt.timedelta(days=1)
    return gun


def kova(d: str, step: str) -> str:
    from cfv_site.data import bucket_of
    return bucket_of(d, step)


def lanes(store, d0: str, d1: str, step: str, sentetik: bool) -> dict:
    """Kova × şerit. mesaj/foto/takvim/odak/video toplam; yer kovadaki gün sayıları {okul, ev, disari}."""
    D = store.density(d0, d1, step)
    step = D["step"]
    out: dict[str, dict] = {}
    for b in D["buckets"]:
        x = out.setdefault(b["d"], {"d": b["d"]})
        for k, kind in _DENS.items():
            if b.get(kind):
                x[k] = b[kind]
    for g, v in store.model().kod_gun.items():
        if d0 <= g <= d1:
            y = out.setdefault(kova(g, step), {"d": kova(g, step)}).setdefault("kod_ayrim", {})
            for k, n in v.items():
                y[k] = y.get(k, 0) + n
    m = store.meta()
    gun = gunluk_sentetik(m["first"] or d0, m["last"] or d1) if sentetik else gunluk_gercek()
    for g, v in gun.items():
        if not (d0 <= g <= d1):
            continue
        x = out.setdefault(kova(g, step), {"d": kova(g, step)})
        for k in ("odak", "video", "ders", "kota"):
            if v.get(k) is not None:
                x[k] = x.get(k, 0) + v[k]
        if v.get("yer"):
            y = x.setdefault("yer", {})
            y[v["yer"]] = y.get(v["yer"], 0) + 1
    return {"step": step, "kaynak": kaynaklar(store, gun), "buckets": [out[k] for k in sorted(out)]}


def kaynaklar(store, gun: dict) -> dict[str, str | None]:
    """Şerit → ilk kayıt günü (öncesi istemcide taralı "kayıt yok")."""
    m = store.model()
    ilk: dict[str, str | None] = {}
    for k, kind in _DENS.items():
        ilk[k] = next((d for d, x in zip(m.days, m.dens) if x.get(kind)), None)
    for k in ("odak", "video", "yer"):
        ilk[k] = min((g for g, v in gun.items() if v.get(k) is not None), default=None)
    return ilk


# ------------------------------------------------------------------ iz şeridi (iğnelenen kişi / grup)
IZ_TUR = {"whatsapp": "mesaj", "instagram": "mesaj", "photo": "foto", "video": "foto"}      # gerisi "diger" (takvim, e-posta, not…)


def grup_kimligi(jid: str) -> str:
    """Grup düğümünün kimliği (g:<bu>): jid dışarı çıkmaz."""
    import hashlib
    return hashlib.sha1(jid.encode()).hexdigest()[:12]


def iz(store, tur: str, kimlik: str, d0: str, d1: str, step: str) -> dict | None:
    """Tek kişinin ya da grubun kova × sayı izi. Yalnız ad + sayı; düğüm olmayan kişi (Tuna, adı çözülmemiş) ve
    gizli (sağlık) kayıtlar yok. Bilinmeyen kimlik → None."""
    from bisect import bisect_left, bisect_right
    from cfv_site.data import bucket_of
    m = store.model()
    out: dict[str, dict] = {}
    ek: dict = {}
    if tur == "kisi":                    # kalıcı uid (ya da 30 Ara'ya kadar eski tamsayı cid) → ekrandaki cid
        cid = store.kisi_cid(kimlik)
        if cid is None or cid in m.dugumsuz:
            return None
        ek = {"uid": m.uid_of.get(cid), "dugum": f"p:{cid}"}
        ad = m.name.get(cid) or "kişi"
        for day, kind, n in m.person_rows(cid, d0, d1):
            b = bucket_of(day, step)
            x = out.setdefault(b, {"d": b, "n": 0})
            x["n"] += n
            k = IZ_TUR.get(kind, "diger")
            x[k] = x.get(k, 0) + n
    elif tur == "grup":
        jid = next((j for j in m.chat_day if grup_kimligi(j) == kimlik), None)
        if jid is None:
            return None
        ad = m.chat_name.get(jid) or "grup"
        rows = m.chat_day[jid]
        days = [d for d, _ in rows]
        for day, n in rows[bisect_left(days, d0):bisect_right(days, d1)]:
            b = bucket_of(day, step)
            x = out.setdefault(b, {"d": b, "n": 0, "mesaj": 0})
            x["n"] += n
            x["mesaj"] += n
    else:
        return None
    return {"tur": tur, "id": kimlik, "ad": ad, "step": step, "buckets": [out[k] for k in sorted(out)], **ek}
