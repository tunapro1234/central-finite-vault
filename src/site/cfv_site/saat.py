"""/zaman saat düzeyi (RAPOR /srv/cfv/arayuz/zaman §0 madde 3, yol haritası adım 2): aralık ≤ 3 gün olunca nabız
şeritleri dakika bloklarına döner. /api/saat?from&to → [{s, a, b, ...}] (a/b yerel saat "YYYY-MM-DDTHH:MM").

Şerit → kaynak (salt okunur; mesaj metni, pencere başlığı, koordinat yok):
    mesaj   cfv.sqlite whatsapp: sohbet başına patlama (≤ 15 dk arayla), n = mesaj sayısı, kim = sohbet adı
            (grup adı sağlık süzgeçli; birebirde kişi adı, adı çözülmemiş ya da Tuna'nın kendisiyse yok)
    foto    cfv.sqlite photo: ≤ 20 dk arayla küme, n
    takvim  cfv.sqlite calendar: başlık (sağlık + [wt] süzgeçli; düğümlerde de görünen ad), tüm gün yazılmaz
    odak    worktrack odak_bloklari.tsv: tespit / workmode blokları
    video   ham worktrack satırları bellekte sınıflanır (worktrack_analiz.Kategorici), yalnız "video" aralıkları çıkar
    yer     konum/ara gps.tsv + ag.tsv: yalnız saat + kategori (ev / okul / dışarı); km ve kaynak sütunu okunmaz
Sentetik kipte gerçek dosya okunmaz: mesaj/foto/takvim sentetik DB'den, odak/video/yer tohumlu üretilir.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import random
import threading
from collections import defaultdict
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site.data import MESAJ_KINDS, SOHBET

EN_UZUN_GUN = 4
MESAJ_ARA, FOTO_ARA, VIDEO_ARA = 15 * 60, 20 * 60, 3 * 60
YER_KAT = {"ev": "ev", "okul": "okul", "kampus": "okul", "istanbul": "disari", "uzak": "disari"}

_kilit = threading.Lock()
_video_onb: dict = {}
_yer_onb: dict = {}


def _yerel(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, DEFAULT_TZ).strftime("%Y-%m-%dT%H:%M")


def _utc_ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _yerel_ts(gun: str, hm: str) -> float:
    return dt.datetime.combine(dt.date.fromisoformat(gun), dt.time.fromisoformat(hm), DEFAULT_TZ).timestamp()


def _imza(*ps: Path) -> tuple:
    out = []
    for p in ps:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p),))
    return tuple(out)


def _kumele(zaman: list[float], ara: float) -> list[tuple[float, float, int]]:
    """Sıralı zaman damgaları → (ilk, son, sayı) kümeleri; ardışık fark > ara ise yeni küme."""
    out: list[list] = []
    for t in sorted(zaman):
        if out and t - out[-1][1] <= ara:
            out[-1][1] = t
            out[-1][2] += 1
        else:
            out.append([t, t, 1])
    return [tuple(x) for x in out]


# ------------------------------------------------------------------------------------------------- DB şeritleri
def _db_olaylari(store, d0: str, d1: str, ts0: float, ts1: float) -> list[dict]:
    m = store.model()
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    g0, g1 = iso(ts0), iso(ts1)                 # (kind, start_utc) dizini
    out: list[dict] = []
    with store.conn() as c:
        sohbet: dict[str, list[float]] = defaultdict(list)
        ad: dict[str, str | None] = {}
        for eid, s, jid, tip, kar in c.execute(
                f"SELECT e.id, e.start_utc, {SOHBET}, json_extract(e.payload, '$.chat_type'), "
                "(SELECT ep.person_id FROM event_person ep WHERE ep.event_id = e.id AND ep.role = 'counterpart' LIMIT 1) "
                f"FROM event e WHERE e.kind IN {MESAJ_KINDS} AND e.start_utc >= ? AND e.start_utc < ? AND {m.gizli}",
                (g0, g1)):
            if not s or tip not in ("dm", "group"):
                continue
            t = _utc_ts(s)
            if not (ts0 <= t < ts1):
                continue
            anahtar = jid or f"e{eid}"
            sohbet[anahtar].append(t)
            if anahtar not in ad:
                if tip == "group":
                    ad[anahtar] = m.chat_name.get(jid)
                else:
                    cid = m.canon_of_person.get(kar)
                    ad[anahtar] = None if cid is None or cid in m.dugumsuz else m.name.get(cid)
        for k, ts in sohbet.items():
            for a, b, n in _kumele(ts, MESAJ_ARA):
                x = {"s": "mesaj", "a": _yerel(a), "b": _yerel(max(b, a + 120)), "n": n}
                if ad.get(k):
                    x["kim"] = ad[k]
                out.append(x)
        foto = [_utc_ts(s) for s, in c.execute(
            f"SELECT e.start_utc FROM event e WHERE e.kind IN ('photo', 'video') AND e.start_utc >= ? AND e.start_utc < ? "
            f"AND {m.gizli}", (g0, g1))]
        for a, b, n in _kumele([t for t in foto if ts0 <= t < ts1], FOTO_ARA):
            out.append({"s": "foto", "a": _yerel(a), "b": _yerel(max(b, a + 180)), "n": n})
        for title, s, e, pl in c.execute(
                "SELECT e.title, e.start_utc, e.end_utc, e.payload FROM event e WHERE e.kind = 'calendar' "
                f"AND e.start_utc >= ? AND e.start_utc < ? AND {m.gizli}", (iso(ts0 - 86400), g1)):
            if not s or not e:
                continue
            try:
                P = json.loads(pl or "{}")
            except ValueError:
                P = {}
            a, b = _utc_ts(s), _utc_ts(e)
            if P.get("all_day") or b - a >= 20 * 3600 or b <= ts0 or a >= ts1:
                continue
            out.append({"s": "takvim", "a": _yerel(a), "b": _yerel(b), "ad": (title or "").strip()[:60]})
    return out


# ---------------------------------------------------------------------------------------------- dosya şeritleri
def _wt_dir() -> Path:
    from cfv import db
    return db.data_dir() / "processed" / "worktrack"


def odak_gercek() -> list[tuple[float, float, str]]:
    p = _wt_dir() / "odak_bloklari.tsv"
    out = []
    if not p.is_file():
        return out
    with p.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            try:
                a = _yerel_ts(r["gun"], r["basla"])
                b = _yerel_ts(r["gun"], r["bitis"])
            except (KeyError, TypeError, ValueError):
                continue
            if b < a:
                b += 86400
            out.append((a, b, "workmode" if (r.get("tur") or "").startswith("workmode") else "tespit"))
    return out


def video_gercek() -> list[tuple[float, float]]:
    """Ham worktrack satırları → birleşik video aralıkları (başlık bellekte kalır). kategori_gunluk.tsv imzasıyla önbellekli:
    analiz her yeni çekimden sonra o dosyayı yeniden yazar."""
    imza = _imza(_wt_dir() / "kategori_gunluk.tsv", _wt_dir() / "kategori.json",
                 _wt_dir() / "ogrenme.json")      # ders-main listesi değişince önbellek düşsün
    with _kilit:
        if _video_onb.get("imza") == imza:
            return _video_onb["v"]
    from cfv import worktrack_analiz as wa
    from cfv.sources import worktrack as wt
    try:
        data = wt.load()
    except (FileNotFoundError, OSError):
        data = {"hostlar": {}}
    cat = wa.Kategorici(wa.load_extra())
    ara: list[list[float]] = []
    for hv in data["hostlar"].values():
        for r in hv["rows"]:
            if not wt.is_active(r) or cat(r.get("class"), r.get("title")) != "video":
                continue
            s, e = wt.row_span(r)
            ara.append([s, e])
    ara.sort()
    v: list[tuple[float, float]] = []
    for s, e in ara:
        if v and s - v[-1][1] <= VIDEO_ARA:
            v[-1] = (v[-1][0], max(v[-1][1], e))
        else:
            v.append((s, e))
    v = [x for x in v if x[1] - x[0] >= 120]
    with _kilit:
        _video_onb.update(imza=imza, v=v)
    return v


def yer_gercek() -> list[tuple[float, float, str]]:
    """konum/ara kanıt noktaları → yer blokları. Her nokta bir sonraki noktaya kadar (en çok 90 dk) sürer;
    aynı kategorideki ardışık bloklar birleşir."""
    kok = Path(os.environ.get("CFV_KONUM", "/srv/cfv/konum")) / "ara"
    gps, ag = kok / "gps.tsv", kok / "ag.tsv"
    imza = _imza(gps, ag)
    with _kilit:
        if _yer_onb.get("imza") == imza:
            return _yer_onb["v"]
    nokta: list[tuple[float, str]] = []
    for p, saat_sut in ((gps, 1), (ag, 1)):
        if not p.is_file():
            continue
        with p.open(encoding="utf-8", newline="") as f:
            for r in csv.reader(f, delimiter="\t"):
                if len(r) < 4 or not (k := YER_KAT.get(r[3].strip())):
                    continue
                hm = r[saat_sut].strip()
                if len(hm) == 2:
                    hm += ":30"
                try:
                    nokta.append((_yerel_ts(r[0], hm), k))
                except ValueError:
                    continue
    nokta.sort()
    v: list[list] = []
    for i, (t, k) in enumerate(nokta):
        son = min(nokta[i + 1][0] if i + 1 < len(nokta) else t + 5400, t + 5400)
        son = max(son, t + 600)
        if v and v[-1][2] == k and t - v[-1][1] <= 5400:
            v[-1][1] = max(v[-1][1], son)
        else:
            v.append([t, son, k])
    out = [tuple(x) for x in v]
    with _kilit:
        _yer_onb.update(imza=imza, v=out)
    return out


def dosya_sentetik(d0: str, d1: str) -> tuple[list, list, list]:
    """Tohumlu örnek: hafta içi okul, akşam video, gündüz odak blokları."""
    odak, video, yer = [], [], []
    g, son = dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)
    while g <= son:
        r = random.Random(f"saat-{g.isoformat()}")
        gs = g.isoformat()
        T = lambda h: _yerel_ts(gs, f"{int(h) % 24:02d}:{int(h % 1 * 60):02d}")  # noqa: E731
        okul = g.weekday() < 5 and r.random() < 0.85
        if okul:
            yer += [(T(0), T(8.2), "ev"), (T(8.2), T(9), "disari"), (T(9), T(15.5 + r.random() * 2), "okul")]
            yer.append((yer[-1][1], yer[-1][1] + 2400, "disari"))
            yer.append((yer[-1][1], T(23.99), "ev"))
        else:
            yer += [(T(0), T(13), "ev"), (T(13), T(16 + r.random() * 3), "disari")]
            yer.append((yer[-1][1], T(23.99), "ev"))
        h = 18.5 if okul else 10.0
        for _ in range(r.randint(1, 3)):
            u = r.uniform(0.6, 2.2)
            if h + u > 23.5:
                break
            odak.append((T(h), T(h + u), "workmode" if r.random() < 0.3 else "tespit"))
            h += u
            if r.random() < 0.6:
                v = r.uniform(0.15, 0.6)
                video.append((T(h + 0.05), T(min(23.9, h + 0.05 + v))))
                h += v + 0.1
            h += r.uniform(0.2, 0.8)
        g += dt.timedelta(days=1)
    return odak, video, yer


# ---------------------------------------------------------------------------------------------------------- uç
def saat(store, d0: str, d1: str, sentetik: bool) -> dict:
    a, b = dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)
    if b < a or (b - a).days > EN_UZUN_GUN:
        raise ValueError("saat düzeyi en çok 4 gün")
    ts0 = _yerel_ts(d0, "00:00")
    ts1 = _yerel_ts(d1, "00:00") + 86400
    out = _db_olaylari(store, d0, d1, ts0, ts1)
    if sentetik:
        odak, video, yer = dosya_sentetik(d0, d1)
    else:
        odak, video, yer = odak_gercek(), video_gercek(), yer_gercek()
    kesis = lambda x0, x1: x1 > ts0 and x0 < ts1  # noqa: E731
    out += [{"s": "odak", "a": _yerel(x0), "b": _yerel(x1), "k": k} for x0, x1, k in odak if kesis(x0, x1)]
    out += [{"s": "video", "a": _yerel(x0), "b": _yerel(x1)} for x0, x1 in video if kesis(x0, x1)]
    out += [{"s": "yer", "a": _yerel(max(x0, ts0)), "b": _yerel(min(x1, ts1)), "k": k} for x0, x1, k in yer if kesis(x0, x1)]
    out.sort(key=lambda x: (x["a"], x["s"]))
    return {"from": d0, "to": d1, "olaylar": out}
