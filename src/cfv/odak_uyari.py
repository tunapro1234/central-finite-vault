"""Odak uyarısı: laptop kullanımı dağılıyorsa Tuna'ya kısa, samimi bir bildirim (laptop-notify) + server-cfv'ye kopya.

    python -m cfv.odak_uyari [--dry-run] [--simdi 2026-12-03T15:00]      (cfv-odak-uyari.timer, 5 dk'da bir)

Kaynak: /srv/worktrack/data/<host>/activity.jsonl (laptop ~15 dk'da bir iter; SALT-OKUR). Açık (bitmemiş) pencere
satırı dosyaya odak değişince yazılır: değerlendirme penceresi verinin son anında biter, gecikme ≤ ~15 dk.
Kategoriler cfv.worktrack_analiz (KURALLAR + özel kategori.json); 1 sa'ten uzun tek pencere sayılmaz (açık kalmış
olabilir; analizle aynı ilke).

Kural (açıklanabilir). Eşikler 2026-12-03'te geçmiş veride (58 gün) 5 dk adımlı canlı simülasyonla seçildi; ölçüt:
tetiklenen pencereden SONRAKİ 30 dk'nın odak/dağılma payı tabandan (odak %73, dağılma %11) kötü mü:
  dağılma > .35 → sonraki 30 dk odak %37, dağılma %43 (güçlü); geçiş > 150/sa + odak yok → odak %49;
  geçiş > 60 → %64 (≈ taban, saatte 60 = pencerelerin medyanı); ≥ 4 kök → %76 (tabandan iyi). Simülasyonda ~1.4 uyarı/gün.
  (a) dagilma   son 45 dk'da video+sosyal+oyun payı > DAGILMA_ESIK
  (b) zapping   son 45 dk'da uygulama geçişi > GECIS_ESIK / saat VE pencerede odak bloğu yok
  (c) agent     son 30 dk'da ≥ KOK_ESIK farklı kök hiyerarşide agent konuşması (her kök ≥ 30 sn; üst seviye hariç)
Değerlendirme için pencerede en az MIN_AKTIF aktif süre gerekir.

Sessizlik: 23:30–06:30; saatte en çok 1, günde en çok 5 uyarı; laptop 20 dk'dır boştaysa ya da veri 25 dk'dan eskiyse
yok; son pencere toplantı uygulamasıysa ya da o an takvimde (birincil takvim, gog-ro salt-okur) insan etkinliği varsa (toplantı/Çerçi/görüşme… ya da
katılımcılı/Meet bağlantılı) yok. Takvim okunamazsa uyarı gider (günlüğe yazılır).
Metin 6 varyanttan, son kullanılanlar tekrar edilmeden seçilir. Durum: data/processed/worktrack/odak-uyari.json.
Ham pencere başlığı hiçbir çıktıya yazılmaz; uyarı metninde yalnız kategori ve sayılar var.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from cfv import db
from cfv import worktrack_analiz as wa
from cfv.sources import worktrack as wt
from cfv.timeutil import DEFAULT_TZ

SRC = Path(os.environ.get("CFV_WORKTRACK_SRC", "/srv/worktrack/data")) / os.environ.get("CFV_ODAK_HOST", "tunarch")
TAIL_BYTES = 4 * 2**20          # canlı dosyanın sonu (~ son günler); tamamı okunmaz
PENCERE = 45 * 60
KOK_PENCERE = 30 * 60
MIN_AKTIF = 20 * 60
DAGILMA_ESIK = 0.35
GECIS_ESIK = 150.0   # istek 60'tı; 60 = pencerelerin medyanı (65/sa), tahmin gücü yok → p95
KOK_ESIK = 6         # istek 4'tü; 4+ kökte sonraki 30 dk odak tabandan yüksek → yalnız aşırı uç (p99.7)
KOK_MIN_SN = 30
BOSTA = 20 * 60
VERI_ESKI = 25 * 60
ARALIK = 60 * 60
GUNLUK_EN_COK = 5
SESSIZ = (dt.time(23, 30), dt.time(6, 30))
UST = {"server-main", "blueprint"}
AGENT_RE = re.compile(r"^(rush|lush|wush)\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s*$")
INSAN_RE = re.compile(r"çerçi|cerci|toplant[ıi]|meeting|görüşme|gorusme|\bcall\b|zoom|\bmeet\b|sunum|mülakat|"
                      r"mulakat|birebir|1:1|randevu", re.I)
GOG = os.environ.get("CFV_GOG", str(db.REPO_ROOT / "src" / "gsync" / "gog-ro"))
BP_TTL = 3600

METIN = {
    "dagilma": [
        "Son 45 dk'nın %{pay}'i {kat}, bu blok olmuyor. 20 dk kalk, su iç, sonra tek işe dön.",
        "Tuna, son 45 dk'da {kat} öne geçti (%{pay}). Ekranı kapat, 10 dk yürü, döndüğünde tek sekme.",
        "Bu blok kaydı: %{pay} {kat}. Kendine gel; 20 dk uzan, alarm kur, sonra en küçük işle başla.",
        "Son 45 dk'nın çoğu {kat} (%{pay}). Mola ver, yüzünü yıka, döndüğünde tek bir görev seç.",
        "Odak gitmiş gibi: %{pay} {kat}. Telefonu bırak, 15 dk dışarı çık ya da uzan.",
        "Tuna, {kat} seni yuttu (%{pay}). 20 dk uyu ya da yürü, sonra yarım kalan işe dön.",
    ],
    "zapping": [
        "Son 45 dk'da saatte {gecis} uygulama değiştirdin, odak bloğu yok. 10 dk kalk, sonra tek pencere.",
        "Tuna, sekmeler arasında gidip geliyorsun (saatte {gecis} geçiş). Mola ver, dönünce tek işe 25 dk.",
        "Bu blok dağıldı: saatte {gecis} pencere geçişi. Su iç, nefes al, sonra en kolay işle başla.",
        "{gecis}/sa geçiş, 25 dk'lık tek odak yok. 20 dk uzan, sonra bir şeyi bitir.",
        "Kafan dağınık görünüyor (saatte {gecis} geçiş). Kalk, 10 dk yürü, tek pencereyle dön.",
        "Tuna, zapping modundasın ({gecis}/sa). Kendine gel: 15 dk mola, sonra tek hedef.",
    ],
    "agent": [
        "Son 30 dk'da {kok} ayrı agent ağacıyla konuştun. 10 dk mola, sonra birine odaklan.",
        "Tuna, {kok} hiyerarşi aynı anda açık; bu blok bölünüyor. Kalk, su iç, dönünce tek ağaç.",
        "{kok} farklı agent kökü arasında koşturuyorsun. Mola ver, sonra en önemlisini seç.",
        "Agent dağınıklığı: 30 dk'da {kok} kök. 15 dk uzaklaş, sonra sırayla tek tek bak.",
        "Tuna, {kok} ağaç birden çok. Kendine gel; 20 dk mola, sonra birini bitir.",
        "Son 30 dk {kok} ayrı işe bölündü. Kalk, nefes al, dönünce tek agentla devam.",
    ],
}
KAT_AD = {"video": "video", "sosyal": "sosyal medya", "oyun": "oyun"}


def state_path() -> Path:
    return db.data_dir() / "processed" / "worktrack" / "odak-uyari.json"


# ---- veri ---------------------------------------------------------------------------------------------------

def read_tail(p: Path, nbytes: int = TAIL_BYTES) -> list[dict]:
    """Canlı dosyanın sonu → satırlar (start sırasında). İlk (yarım) satır ve okunamayanlar atılır."""
    with open(p, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - nbytes))
        data = f.read()
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]
    if data and not data.endswith(b"\n"):
        lines = lines[:-1]   # yazılırken kopyalanmış son satır
    rows = []
    for ln in lines:
        r = wt.parse_line(ln.decode("utf-8", "replace"))
        if r and "start" in r:
            rows.append(r)
    rows.sort(key=lambda r: wt._f(r.get("start")))
    return rows


def pencere(rows: list[dict], t0: float, t1: float) -> list[tuple[float, float, dict]]:
    """[t0, t1)'e kırpılmış aktif satırlar; 1 sa'ten uzun tek pencere hariç."""
    out = []
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        if e <= t0 or s >= t1 or e - s > wt.LONG_ROW:
            continue
        out.append((max(s, t0), min(e, t1), r))
    return out


# ---- hiyerarşi (bp ağacı) ----------------------------------------------------------------------------------

class Hiyerarsi:
    """Agent adı → kök hiyerarşi (server-main'in hemen altındaki ata). Üst seviye (server-main, blueprint) 'UST'."""

    def __init__(self, parents: dict[str, str | None]):
        self.par = parents
        self.names = sorted(parents)

    @classmethod
    def from_bp(cls, cache: Path | None = None) -> Hiyerarsi:
        cache = cache or db.data_dir() / "processed" / "worktrack" / ".bp-agaci.json"
        try:
            if time.time() - cache.stat().st_mtime < BP_TTL:
                return cls(json.loads(cache.read_text()))
        except (OSError, ValueError):
            pass
        par: dict[str, str | None] = {}
        try:
            st = json.loads(subprocess.run(["bp", "status", "--json"], capture_output=True, text=True,
                                           timeout=60).stdout)
            par = {a["name"]: a.get("parent") for a in st["agents"]}
            ar = json.loads(subprocess.run(["bp", "archive", "--list", "--json"], capture_output=True, text=True,
                                           timeout=60).stdout)
            for x in ar:
                a = x.get("agent", x)
                par.setdefault(a["name"], a.get("parent"))
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(par))
            os.replace(tmp, cache)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            try:
                par = json.loads(cache.read_text())
            except (OSError, ValueError):
                par = {}
        return cls(par)

    def _root(self, n: str) -> str:
        seen = set()
        while self.par.get(n) and self.par[n] != "server-main" and n not in seen:
            seen.add(n)
            n = self.par[n]
        return n

    def _resolve(self, n: str) -> str | None:
        if n in self.par:
            return n
        kids = [k for k in self.names if k.startswith(n + "-")]
        if kids:
            return Counter(self._root(k) for k in kids).most_common(1)[0][0]
        m = difflib.get_close_matches(n, self.names, n=1, cutoff=0.85)
        return m[0] if m else None

    def kok(self, cmd: str, n: str) -> str:
        if cmd != "rush":   # lush = laptop, wush = ayrı makine: bp ağacında yok → ön ek kök
            return "UST" if n == "main" else f"{cmd}:{re.sub(r'[0-9]+$', '', n.split('-')[0])}"
        r = self._resolve(n)
        if r is None:
            return n.split("-")[0]
        k = self._root(r)
        return "UST" if (r in UST or r.startswith("server-main") or k in UST or k.startswith("server-main")) else k


# ---- ölçüm --------------------------------------------------------------------------------------------------

def olc(rows: list[dict], t1: float, cat, hy: Hiyerarsi | None) -> dict:
    """t1'de biten pencereler için ölçüler (başlık içermez)."""
    w = pencere(rows, t1 - PENCERE, t1)
    akt = sum(e - s for s, e, _ in w)
    kat = Counter()
    for s, e, r in w:
        kat[cat(r.get("class"), r.get("title"))] += e - s
    dag = {k: v for k, v in kat.items() if k in wa.DAGITICI}
    gecis = sum(1 for (_, _, a), (_, _, b) in zip(w, w[1:]) if a.get("class") != b.get("class"))
    # odak bloğu: pencereyle kesişen satırlar üzerinde (blok pencerenin başından önce başlamış olabilir)
    full = [r for r in rows if wt.row_span(r)[1] > t1 - PENCERE - 3600 and wt.row_span(r)[0] < t1]
    odak = [f for f in wa.focus_blocks(full, cat) if f["end"] > t1 - PENCERE and f["start"] < t1]
    kok = Counter()
    if hy is not None:
        for s, e, r in pencere(rows, t1 - KOK_PENCERE, t1):
            m = AGENT_RE.match((r.get("title") or "").strip())
            if m and cat(r.get("class"), r.get("title")) in ("agent", "terminal"):
                kok[hy.kok(m.group(1), m.group(2))] += e - s
    koks = sorted(k for k, v in kok.items() if k != "UST" and v >= KOK_MIN_SN)
    return {"aktif_dk": round(akt / 60, 1), "dagilma": round(sum(dag.values()) / akt, 3) if akt else 0.0,
            "dagilma_kat": max(dag, key=dag.get) if dag else None,
            "gecis_saat": round(gecis / (akt / 3600), 1) if akt else 0.0, "odak_blogu": bool(odak),
            "kok": len(koks)}


def nedenler(m: dict, esik: dict | None = None) -> list[str]:
    e = {"dagilma": DAGILMA_ESIK, "gecis": GECIS_ESIK, "kok": KOK_ESIK, **(esik or {})}
    if m["aktif_dk"] * 60 < MIN_AKTIF:
        return []
    out = []
    if m["dagilma"] > e["dagilma"]:
        out.append("dagilma")
    if m["gecis_saat"] > e["gecis"] and not m["odak_blogu"]:
        out.append("zapping")
    if m["kok"] >= e["kok"]:
        out.append("agent")
    return out


# ---- sınırlar -----------------------------------------------------------------------------------------------

def sessiz_saat(now: dt.datetime) -> bool:
    t = now.astimezone(DEFAULT_TZ).time()
    return t >= SESSIZ[0] or t < SESSIZ[1]


def sinir(state: dict, now: dt.datetime) -> str | None:
    """Saatte 1 / günde 5. Döner: engel sebebi ya da None."""
    sent = [dt.datetime.fromisoformat(x["zaman"]) for x in state.get("gonderilen", [])]
    if sent and (now - max(sent)).total_seconds() < ARALIK:
        return "saatte-1"
    today = now.astimezone(DEFAULT_TZ).date()
    if sum(1 for t in sent if t.astimezone(DEFAULT_TZ).date() == today) >= GUNLUK_EN_COK:
        return "gunde-5"
    return None


def insan_etkinligi(events: list[dict], now: dt.datetime) -> bool:
    """O an süren (saatli) etkinlik insanla mı: anahtar sözcük ya da başka katılımcı/Meet bağlantısı."""
    for e in events:
        if e.get("status") == "cancelled":
            continue
        try:
            s = dt.datetime.fromisoformat(e["start"]["dateTime"])
            en = dt.datetime.fromisoformat(e["end"]["dateTime"])
        except (KeyError, TypeError, ValueError):
            continue   # tüm gün etkinliği ya da bozuk: sayılmaz
        if not (s <= now < en):
            continue
        txt = f"{e.get('summary') or ''} {(e.get('description') or '')[:300]}"
        if INSAN_RE.search(txt):
            return True
        if e.get("hangoutLink") or e.get("conferenceData"):
            return True
        if sum(1 for a in e.get("attendees") or [] if not a.get("self")) >= 1:
            return True
    return False


def takvim(now: dt.datetime) -> list[dict]:
    """Birincil takvimde now'ı kapsayan etkinlikler (gog-ro: yalnız calendar events geçer)."""
    from cfv.gcal_sync import account
    f = (now - dt.timedelta(hours=12)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t = (now + dt.timedelta(minutes=1)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = subprocess.run([GOG, "--enable-commands=calendar", "--no-input", "--color=never", "--account", account(),
                        "calendar", "events", "primary", "--from", f, "--to", t, "--json"],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"gog rc={p.returncode}: {p.stderr.strip()[:200]}")
    d = json.loads(p.stdout)
    return d.get("events", []) if isinstance(d, dict) else d


# ---- metin --------------------------------------------------------------------------------------------------

def metin(neden: str, m: dict, state: dict) -> tuple[str, int]:
    """Varyant: bu nedende son kullanılanlardan farklı (döngü) — aynı cümle art arda gelmez."""
    used = [x["varyant"] for x in state.get("gonderilen", []) if x.get("neden") == neden]
    i = (used[-1] + 1) % len(METIN[neden]) if used else 0
    kat = KAT_AD.get(m.get("dagilma_kat") or "", "video/sosyal")
    return METIN[neden][i].format(pay=round(m["dagilma"] * 100), kat=kat, gecis=round(m["gecis_saat"]),
                                  kok=m["kok"]), i


# ---- durum --------------------------------------------------------------------------------------------------

def load_state(p: Path | None = None) -> dict:
    try:
        return json.loads((p or state_path()).read_text())
    except (OSError, ValueError):
        return {"gonderilen": []}


def save_state(state: dict, p: Path | None = None) -> None:
    p = p or state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat()
    state["gonderilen"] = [x for x in state.get("gonderilen", []) if x["zaman"] >= cut][-200:]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


# ---- karar --------------------------------------------------------------------------------------------------

def karar(rows: list[dict], now: dt.datetime, state: dict, cat, hy, *, mtime: float | None = None,
          takvim_fn=takvim) -> dict:
    """Tek tur: {'karar': 'gonder'|'yok', 'sebep': ..., 'olcum': ..., 'metin': ...}. Yan etki yok."""
    out: dict = {"zaman": now.isoformat(timespec="seconds")}
    if sessiz_saat(now):
        return {**out, "karar": "yok", "sebep": "sessiz-saat"}
    ts = now.timestamp()
    if mtime is not None and ts - mtime > VERI_ESKI:
        return {**out, "karar": "yok", "sebep": "veri-eski"}
    act_end = max((wt.row_span(r)[1] for r in rows if wt.is_active(r) and wt.row_span(r)[0] <= ts), default=None)
    ref = min(ts, mtime) if mtime is not None else ts
    if act_end is None or ref - act_end > BOSTA:
        return {**out, "karar": "yok", "sebep": "bosta"}
    t1 = min(ts, max(wt.row_span(r)[1] for r in rows if wt.row_span(r)[0] <= ts))
    son = max((r for r in rows if wt.is_active(r) and wt.row_span(r)[0] <= ts), key=lambda r: wt.row_span(r)[1])
    if cat(son.get("class"), son.get("title")) == "toplanti":   # görüntülü görüşme penceresi açık
        return {**out, "karar": "yok", "sebep": "toplantida"}
    m = olc(rows, t1, cat, hy)
    out["olcum"] = m
    ns = nedenler(m)
    if not ns:
        return {**out, "karar": "yok", "sebep": "normal"}
    out["nedenler"] = ns
    lim = sinir(state, now)
    if lim:
        return {**out, "karar": "yok", "sebep": lim}
    try:
        if insan_etkinligi(takvim_fn(now), now):
            return {**out, "karar": "yok", "sebep": "takvimde-insan"}
    except Exception as e:  # takvim okunamazsa uyarı gider; sebep günlüğe
        out["takvim_hata"] = f"{type(e).__name__}: {str(e)[:120]}"
    neden = ns[0]
    txt, i = metin(neden, m, state)
    return {**out, "karar": "gonder", "neden": neden, "varyant": i, "metin": txt}


def gonder(txt: str) -> list[str]:
    errs = []
    for cmd in (["laptop-notify", "Odak", txt, "normal"], ["bp", "msg", "server-cfv", f"[odak-uyari] Tuna'ya: {txt}"]):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if p.returncode != 0:
                errs.append(f"{cmd[0]} rc={p.returncode}")
        except (OSError, subprocess.SubprocessError) as e:
            errs.append(f"{cmd[0]}: {type(e).__name__}")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="karar ver ve yaz, bildirim gönderme, durumu değiştirme")
    ap.add_argument("--simdi", help="bu anda değerlendir (yerel ISO; deneme için, --dry-run ile)")
    args = ap.parse_args(argv)
    now = (dt.datetime.fromisoformat(args.simdi).replace(tzinfo=DEFAULT_TZ) if args.simdi
           else dt.datetime.now(DEFAULT_TZ))
    if args.simdi and not args.dry_run:
        ap.error("--simdi yalnız --dry-run ile")
    p = SRC / "activity.jsonl"
    try:
        rows = read_tail(p)
        mtime = None if args.simdi else p.stat().st_mtime
    except OSError as e:
        print(json.dumps({"karar": "yok", "sebep": f"kaynak yok: {e}"}, ensure_ascii=False))
        return 0
    state = load_state()
    cat = wa.Kategorici(wa.load_extra())
    res = karar(rows, now, state, cat, Hiyerarsi.from_bp(), mtime=mtime)
    if res["karar"] == "gonder" and not args.dry_run:
        res["hata"] = gonder(res["metin"])
        state.setdefault("gonderilen", []).append({k: res[k] for k in ("zaman", "neden", "varyant", "olcum")})
    if not args.dry_run:
        state["son_tur"] = {k: v for k, v in res.items() if k != "metin"}
        save_state(state)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
