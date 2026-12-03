"""Gelecek paneli — "Bugün: model vs ben" (statik sayfa üreteci; JS yok, dosya.tunapro.xyz sandbox'ında çalışır).

    PYTHONPATH=src/site .venv/bin/python -m cfv_site.gelecek [--gun 2026-12-04] [--cikti x.html] [--simdi HH:MM]

Girdi (hepsi salt okunur):
  dondurulmuş tahmin   $CFV_TAHMIN/donmus/<gün>.json (değiştirilmez)
  gerçekleşen          $CFV_AKTIVITE (laptop worktrack activity.jsonl, 15 dk'da bir gelir)
  saat profili         $CFV_VERIM/saat-profili.tsv (geçmiş EV/OKUL günlerinin saatlik ortalaması)
  geçmiş günler        $CFV_TAHMIN/ozellikler.tsv (modelin hedef değerleri) + processed/worktrack/odak_bloklari.tsv
  model hatası         $CFV_TAHMIN/cv-odak_dk.tsv (zaman sıralı CV: gerçek − model)
Odak/aktif/dağıtıcı tanımları cfv.worktrack_analiz'den import edilir (kopya yok).
Çıktıda pencere başlığı, mesaj ya da kişi adı YOK: yalnız sayılar ve kategori dışı özetler.
"""

from __future__ import annotations

import argparse
import base64
import bisect
import datetime as dt
import html
import json
import os
import sys
from pathlib import Path

from cfv import db
from cfv import worktrack_analiz as wa
from cfv.sources import worktrack as wt
from cfv.timeutil import DEFAULT_TZ

STIL = Path(__file__).parent / "gelecek_stil"
AKSAM_SAAT = 22                  # bu saatten sonra günün sonucu tek cümleyle yazılır
GECMIS_GUN = 60
X0, X1 = 6, 24                   # grafik saat aralığı
MISAFIR_VARSAYILAN = (10.5, 16.5)  # tahmindeki "PC başında değil" bloğu (cerci_blok_payi varsa)
GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def tahmin_dir() -> Path:
    return Path(os.environ.get("CFV_TAHMIN", "/srv/cfv/tahmin"))


def verim_dir() -> Path:
    return Path(os.environ.get("CFV_VERIM", "/srv/cfv/verim"))


def aktivite_path() -> Path:
    return Path(os.environ.get("CFV_AKTIVITE", "/srv/worktrack/data/tunarch/activity.jsonl"))


# ------------------------------------------------------------------------------------------- tahmin
def tahmin_oku(p: Path) -> dict:
    """Dondurulmuş JSON → panelin kullandığı aralıklar. "Dürüst" aralık = [son 7 gün tabanı, model noktası],
    misafir bloğu varsa ikisinden de o bloğun payı (cerci_blok_payi) düşülür (SONUC.md'deki hesap).
    Gece dondurması "misafir_blok": null yazar (blok yok); anahtar hiç yoksa (4 Ara elle dondurulan) eski varsayım."""
    d = json.loads(p.read_text())
    h, yo = d["hedefler"], d["yarin_ozellik"]
    if "misafir_blok" in d:
        misafir = tuple(d["misafir_blok"]) if d["misafir_blok"] else None
    else:
        misafir = MISAFIR_VARSAYILAN if d.get("cerci_blok_payi") else None
    c = (d.get("cerci_blok_payi") or {}) if misafir else {}
    ko, ka, kd = 1 - c.get("odak", 0), 1 - c.get("aktif", 0), 1 - c.get("dag", 0)
    dag_k = kd / ka if ka else 1.0
    return {
        "gun": d["hedef"], "uretim": d.get("uretim", ""), "egitim_gun": d.get("egitim_gun"),
        "yer": "OKUL" if yo.get("yer_okul") else "EV",
        "misafir": misafir,
        "odak": sorted([yo["son7_odak"] * ko, h["odak_dk"]["nokta"] * ko]),
        "aktif": sorted([yo["son7_aktif"] * ka, h["net_aktif_dk"]["nokta"] * ka]),
        "dag": sorted([yo["son7_dagilma"] * dag_k, h["dagilma_payi"]["nokta"] * dag_k]),
        "model_odak": h["odak_dk"]["nokta"],
        "panel": d.get("panel") or {},
        "uyarilar": d.get("uyarilar") or [],
        "dogruluk": dogruluk_notu(d),
    }


def dogruluk_notu(d: dict) -> str | None:
    """Odak tahmininin dürüst karnesi: model ile "son 7 günün ortalaması" tabanının zaman sıralı CV hatası (MAE, dk/gün).
    Fark %5'ten azsa "başabaş"; son 15 gün ayrıca yazılır (yakın dönemde taban önde olabilir)."""
    h = (d.get("hedefler") or {}).get("odak_dk") or {}
    mae, m15 = h.get("mae") or {}, h.get("mae_son15") or {}
    m, t = mae.get("model"), mae.get("son7")
    if m is None or t is None or t <= 0:
        return None
    fark = (t - m) / t
    hukum = ("başabaş" if abs(fark) < 0.05 else f"model %{fark * 100:.0f} daha iyi" if fark > 0
             else f"taban %{-fark * 100:.0f} daha iyi")
    ag = d.get("agirlik") or {}
    yontem = ""
    if ag:
        yontem = (" Model zaman ağırlıklı (yarı ömür {:.0f} gün)." if (ag.get("secim") or {}).get("odak_dk") == "agirlikli"
                  else " Model ağırlıksız (ağırlıklı koşu daha kötüydü).").format(ag.get("yari_omur_gun") or 21)
    s15 = ""
    if m15.get("model") is not None and m15.get("son7") is not None:
        s15 = f" Son 15 günde model {m15['model']:.0f}, taban {m15['son7']:.0f} dk."
    return (f"Dürüst not: odak tahmininin geçmiş hatası ortalama {m:.0f} dk/gün, \"son 7 günün ortalaması\" "
            f"{t:.0f} dk/gün; {hukum}.{s15}{yontem}")


def _tsv(p: Path) -> list[dict]:
    lines = p.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def profil(p: Path | list, yer: str, misafir: tuple[float, float] | None) -> list[float]:
    """Gün içi birikimli odak payı F[k] (k = 0..24, saat başları; F[24] = 1). Misafir bloğunda PC yok sayılır.
    p: saat-profili.tsv ya da donmuş dosyadaki [[yer, saat, odak_dk_ort], ...]."""
    w = [0.0] * 24
    satir = p if isinstance(p, list) else [(r["yer"], r["saat"], r["odak_dk_ort"]) for r in _tsv(p)]
    for y, sa, od in satir:
        if y == yer:
            w[int(sa)] = float(od)
    if misafir:
        a, b = misafir
        for hh in range(24):
            w[hh] *= 1 - max(0.0, min(hh + 1, b) - max(hh, a))
    tot = sum(w) or 1.0
    F = [0.0]
    for hh in range(24):
        F.append(F[-1] + w[hh] / tot)
    return F


def at(F: list[float], t: float) -> float:
    """Eşit aralıklı birikim noktalarından (0..24 saat; 25 nokta = saatlik, 97 = çeyrek) doğrusal ara değer."""
    n = len(F) - 1
    u = min(max(t, 0.0), 24.0) * n / 24
    k = min(int(u), n - 1)
    return F[k] + (F[k + 1] - F[k]) * (u - k)


def hatalar(p: Path) -> list[float]:
    return [float(r["gercek"]) - float(r["model"]) for r in _tsv(p)]


def yuzdelik(orneklem: list[float], x: float) -> float:
    if not orneklem:
        return float("nan")
    s = sorted(orneklem)
    lo, hi = bisect.bisect_left(s, x), bisect.bisect_right(s, x)
    return (lo + hi) / 2 / len(s)


def nicelik(orneklem: list[float], q: float) -> float:
    s = sorted(orneklem)
    i = q * (len(s) - 1)
    k = int(i)
    return s[k] + (s[min(k + 1, len(s) - 1)] - s[k]) * (i - k)


# ------------------------------------------------------------------------------------------- gerçekleşen
def bugun_satirlari(p: Path, gun: dt.date, kuyruk: int = 4 << 20) -> list[dict]:
    """activity.jsonl'den yalnız günün (ve gece yarısını aşan önceki) satırları. Önce dosyanın sonuna bakar."""
    t0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp() - 6 * 3600
    t1 = t0 + 30 * 3600
    size = p.stat().st_size
    with p.open("rb") as fh:
        fh.seek(max(0, size - kuyruk))
        data = fh.read()
    lines = data.split(b"\n")
    if size > kuyruk:
        lines = lines[1:]  # yarım satır
        try:
            if json.loads(lines[0])["start"] > t0:
                return bugun_satirlari(p, gun, kuyruk * 4) if kuyruk < size else []
        except (ValueError, KeyError, IndexError):
            pass
    out = []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
            s = float(r["start"])
        except (ValueError, KeyError, TypeError):
            continue
        if t0 <= s < t1:
            out.append(r)
    out.sort(key=lambda r: float(r["start"]))
    return out


KOVA = 900  # sn; gerçekleşen eğri çeyrek saatlik (96 kova)


def _kovala(arr: list[float], d0: float, s: float, e: float, dk: float):
    """[s, e) aralığına düşen dk'yı günün çeyrek kovalarına süreyle orantılı dağıt."""
    span = e - s
    if span <= 0:
        return
    for q in range(max(0, int((s - d0) // KOVA)), min(len(arr), int((e - d0) // KOVA) + 1)):
        ov = wa._overlap(s, e, d0 + q * KOVA, d0 + (q + 1) * KOVA)
        if ov:
            arr[q] += dk * ov / span


def gerceklesen(rows: list[dict], gun: dt.date, cat) -> dict:
    """Çeyrek saat başına (96) odak / net aktif / dağıtıcı dakikası + son veri anı (yerel saat, ondalık).
    Gün sınırı yerel gece yarısı (DST yok: Europe/Istanbul sabit +03)."""
    n = 86400 // KOVA
    odak, aktif, dag = [0.0] * n, [0.0] * n, [0.0] * n
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp()
    son = None
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        k = cat(r.get("class"), r.get("title"))
        if e - s <= wt.LONG_ROW:  # net aktif: 1 saatten uzun tek pencere hariç
            _kovala(aktif, d0, s, e, (e - s) / 60)
        if k in wa.DAGITICI:
            _kovala(dag, d0, s, e, (e - s) / 60)
        if s < d0 + 86400 and e > d0:
            son = max(son or 0, min(e, d0 + 86400))
    for b in wa.focus_blocks(rows, cat):
        if wa._local(b["start"]).date() == gun:
            _kovala(odak, d0, b["start"], b["end"], b["active"] / 60)
    return {"odak": odak, "aktif": aktif, "dag": dag,
            "son": (son - d0) / 3600 if son else None}


def birikim(saatlik: list[float]) -> list[float]:
    c = [0.0]
    for v in saatlik:
        c.append(c[-1] + v)
    return c


# ------------------------------------------------------------------------------------------- geçmiş
def gecmis(ozellik: Path | list, bloklar: Path, gun: dt.date, n: int = GECMIS_GUN) -> list[dict]:
    """Son n tam günün (bugünden önce) günlük odak toplamı + saat başı birikimli odak eğrisi.
    ozellik: modelin ozellikler.tsv'si ya da donmuş dosyadaki [[tarih, odak_dk], ...]."""
    if isinstance(ozellik, list):
        gunler = [{"tarih": t, "odak_dk": v} for t, v in ozellik]
    else:
        gunler = [r for r in _tsv(ozellik) if r.get("odak_dk") and r["odak_dk"] != "nan"]
    gunler = [r for r in gunler if r["tarih"] < gun.isoformat()][-n:]
    curves = {r["tarih"]: [0.0] * 24 for r in gunler}
    if bloklar.is_file():
        for r in _tsv(bloklar):
            if r.get("tur") != "tespit" or r["gun"] not in curves:
                continue
            a = int(r["basla"][:2]) + int(r["basla"][3:]) / 60
            b = int(r["bitis"][:2]) + int(r["bitis"][3:]) / 60
            if b <= a:
                b = 24.0
            for hh in range(24):
                ov = max(0.0, min(hh + 1, b) - max(hh, a))
                if ov:
                    curves[r["gun"]][hh] += float(r["aktif_dk"]) * ov / (b - a)
    return [{"gun": r["tarih"], "odak": float(r["odak_dk"]), "egri": birikim(curves[r["tarih"]])} for r in gunler]


# ------------------------------------------------------------------------------------------- hesap
def hesapla(T: dict, F: list[float], G: dict, past: list[dict], err: list[float], simdi: float, aksam: bool) -> dict:
    lo, hi = T["odak"]
    mid = (lo + hi) / 2
    orneklem = [max(0.0, mid + e) for e in err]
    c_odak, c_akt, c_dag = birikim(G["odak"]), birikim(G["aktif"]), birikim(G["dag"])
    t = simdi if G["son"] is None else min(simdi, max(G["son"], 0.0))
    if aksam:
        t = 24.0
    odak_now, akt_now, dag_now = at(c_odak, t), at(c_akt, t), at(c_dag, t)
    f = at(F, t)
    pace = [x * f for x in orneklem]
    past_now = [at(p["egri"], t) for p in past]
    past_final = [p["odak"] for p in past]
    best = max(past, key=lambda p: p["odak"]) if past else None
    best_now = max(past, key=lambda p: at(p["egri"], t)) if past else None
    return {
        "t": t, "son": None if G["son"] is None else (G["son"] if aksam else min(G["son"], simdi)),
        "odak": odak_now, "aktif": akt_now, "dag_pay": dag_now / akt_now if akt_now else 0.0,
        "beklenen": (lo * f, hi * f), "f": f,
        "model_yuzdelik": yuzdelik(pace, odak_now) if f >= 0.05 else None,
        "gecmis_yuzdelik_simdi": yuzdelik(past_now, odak_now) if past else None,
        "gecmis_yuzdelik_gun": yuzdelik(past_final, odak_now) if past else None,
        "en_iyi": best and {"gun": best["gun"], "odak": best["odak"]},
        "en_iyi_simdi": best_now and {"gun": best_now["gun"], "odak": at(best_now["egri"], t)},
        "dis_bant": (nicelik(orneklem, 0.1), nicelik(orneklem, 0.9)),
        "egriler": {"odak": c_odak},
    }


# ------------------------------------------------------------------------------------------- sayfa
def _tarih(g: dt.date) -> str:
    return f"{GUNLER[g.weekday()]} {g.day} {AYLAR[g.month - 1]}"


def _hm(t: float) -> str:
    m = int(round(t * 60))
    return f"{m // 60:02d}:{m % 60:02d}"


def _pct(x: float | None) -> str:
    return "–" if x is None else f"%{x * 100:.0f}"


_BIR = {1: "inden", 2: "sinden", 3: "ünden", 4: "ünden", 5: "inden", 6: "sından", 7: "sinden", 8: "inden", 9: "undan"}
_ON = {1: "undan", 2: "sinden", 3: "undan", 4: "ından", 5: "sinden", 6: "ından", 7: "inden", 8: "inden", 9: "ından"}


def pct_ek(x: float) -> str:
    """'%67'sinden' — sayının okunuşuna göre ek (yetmiş yedi → -sinden, kırk → -ından)."""
    n = int(round(x * 100))
    ek = "ından" if n == 0 else "ünden" if n == 100 else _BIR.get(n % 10) or _ON[n // 10 % 10]
    return f"%{n}'{ek}"


def _gun_ad(iso: str) -> str:
    g = dt.date.fromisoformat(iso)
    return f"{g.day} {AYLAR[g.month - 1]}"


def cumle(T: dict, R: dict, aksam: bool) -> str:
    lo, hi = T["odak"]
    x = R["odak"]
    if aksam:
        s = f"Model {lo:.0f}–{hi:.0f} dk dedi, sen {x:.0f} dk yaptın"
        if R["gecmis_yuzdelik_gun"] is not None:
            s += f": geçmiş günlerin {pct_ek(R['gecmis_yuzdelik_gun'])} iyi"
        if R["en_iyi"] and x > R["en_iyi"]["odak"]:
            s += " — geçmişin en iyi gününü geçtin"
        return s + "."
    if R["f"] < 0.05:
        return f"Model bugün için {lo:.0f}–{hi:.0f} dk odak diyor; gün henüz başlamadı."
    a, b = R["beklenen"]
    durum = "modelin üstündesin" if x > b else ("modelin altındasın" if x < a else "model aralığındasın")
    return f"{_hm(R['t'])} itibarıyla {x:.0f} dk odak; bu saatte beklenen {a:.0f}–{b:.0f}: {durum}."


def svg(T: dict, F: list[float], R: dict, past: list[dict], W: int = 1000, H: int = 400, fs: int = 13,
        cls: str = "") -> str:
    L, Rm, Tp, B = 3.2 * fs, 10, 12, 2.4 * fs
    lo, hi = T["odak"]
    olo, ohi = R["dis_bant"]
    ymax = max([ohi, hi, R["odak"]] + [p["odak"] for p in past] + [100])
    ymax = 100 * (int(ymax // 100) + 1)

    def X(h):
        return L + (h - X0) / (X1 - X0) * (W - L - Rm)

    def Y(v):
        return Tp + (1 - v / ymax) * (H - Tp - B)

    hrs = [X0 + i * 0.25 for i in range(int((X1 - X0) * 4) + 1)]

    def path(fn, hs=hrs):
        return "M" + " L".join(f"{X(h):.1f},{Y(fn(h)):.1f}" for h in hs)

    def band(a, b):
        up = " L".join(f"{X(h):.1f},{Y(b * at(F, h)):.1f}" for h in hrs)
        dn = " L".join(f"{X(h):.1f},{Y(a * at(F, h)):.1f}" for h in reversed(hrs))
        return f"M{up} L{dn}Z"

    o = [f'<svg class="{cls}" viewBox="0 0 {W} {H}" role="img" style="font-size:{fs}px" '
         f'aria-label="Birikimli odak dakikası: model aralığı ve gerçek">']
    for v in range(0, ymax + 1, 100 if ymax <= 600 else 200):
        o.append(f'<line class="grid" x1="{L}" x2="{W - Rm}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="axis" x="{L - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{v}</text>')
    for h in range(X0, X1 + 1, 3):
        o.append(f'<text class="axis" x="{X(h):.1f}" y="{H - 0.6 * fs:.1f}" text-anchor="middle">{h:02d}</text>')
    if T["misafir"]:
        a, b = T["misafir"]
        o.append(f'<rect class="misafir" x="{X(a):.1f}" y="{Tp}" width="{X(b) - X(a):.1f}" height="{H - Tp - B}"/>')
    for p in past:
        o.append(f'<path class="past" d="{path(lambda h, e=p["egri"]: at(e, h))}"/>')
    if R["en_iyi"]:
        e = next(p["egri"] for p in past if p["gun"] == R["en_iyi"]["gun"])
        o.append(f'<path class="best" d="{path(lambda h: at(e, h))}"/>')
    o.append(f'<path class="band-out" d="{band(olo, ohi)}"/>')
    o.append(f'<path class="band" d="{band(lo, hi)}"/>')
    o.append(f'<path class="mid" d="{path(lambda h: (lo + hi) / 2 * at(F, h))}"/>')
    t = R["t"]
    c = R["egriler"]["odak"]
    real = [h for h in hrs if h <= t] + ([t] if t not in hrs else [])
    if t > X0 and real:
        o.append(f'<path class="real" d="{path(lambda h: at(c, h), real)}"/>')
        o.append(f'<circle class="now" cx="{X(t):.1f}" cy="{Y(at(c, t)):.1f}" r="{fs * 0.38:.1f}"/>')
        if t < 24:
            o.append(f'<line class="nowline" x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{Tp}" y2="{H - B}"/>')
    o.append("</svg>")
    return "".join(o)


EK_CSS = """
.chart .past{fill:none;stroke:#d9d9d4;stroke-width:1;opacity:.45}
.chart .best{fill:none;stroke:#73736c;stroke-width:1.5;stroke-dasharray:5 4}
.chart .band{fill:var(--accent);opacity:.16}.chart .band-out{fill:var(--accent);opacity:.06}
.chart .mid{fill:none;stroke:var(--accent);stroke-width:1.5;stroke-dasharray:3 4}
.chart .real{fill:none;stroke:var(--text);stroke-width:2.6}.chart .now{fill:var(--text)}
.chart .nowline{stroke:var(--border-strong);stroke-dasharray:2 3}.chart .misafir{fill:#f6f6f4}
.chart .axis{font-size:inherit}.chart svg.dar{display:none}
@media (max-width:640px){.chart svg.genis{display:none}.chart svg.dar{display:block}.kpi:last-child{grid-column:1/-1}}
.nw{white-space:nowrap}
.legend{display:flex;flex-wrap:wrap;gap:6px 20px;font-size:13.5px;color:var(--muted);margin:0;padding:0;list-style:none}
.legend li{display:flex;align-items:center;gap:8px}.legend i{display:inline-block;width:18px;height:0;border-top:2.6px solid var(--text)}
.legend i.b{border:0;height:10px;background:var(--accent);opacity:.3}.legend i.p{border-top:1.5px dashed #73736c}
.legend i.g{border-top:1px solid #d9d9d4}.legend i.m{border:0;height:10px;background:#f6f6f4;outline:1px solid #ececea}
.kpi .v small{font-size:15px;color:var(--muted);font-weight:400;margin-left:4px}
@media (max-width:600px){.head h1{font-size:25px}:root{--gutter:16px}}
"""


def sayfa_css() -> str:
    """site-yap şablon stili, font gömülü (tek dosya)."""
    css = (STIL / "stil.css").read_text()
    font = base64.b64encode((STIL / "hanken-grotesk.woff2").read_bytes()).decode()
    return css.replace('url("fonts/hanken-grotesk.woff2")', f'url(data:font/woff2;base64,{font})')


def sayfa(T: dict, F: list[float], R: dict, past: list[dict], gun: dt.date, simdi: dt.datetime, aksam: bool) -> str:
    css = sayfa_css()
    lo, hi = T["odak"]
    alo, ahi = T["aktif"]
    dlo, dhi = T["dag"]
    a, b = R["beklenen"]
    x = R["odak"]
    dot = "good" if x > b else ("warn" if x < a else "accent")
    if R["f"] < 0.05 and not aksam:
        dot = ""
    e = html.escape
    guncel = f"{simdi:%H:%M}" if simdi.date() == gun else f"{simdi.day} {AYLAR[simdi.month - 1][:3]} {simdi:%H:%M}"
    my = R["model_yuzdelik"]
    gy = R["gecmis_yuzdelik_simdi"] if (R["f"] >= 0.05 or aksam) else None
    best = R["en_iyi"]
    best_now = R["en_iyi_simdi"]
    veri = "bugün için veri yok" if R["son"] is None else f"son veri {_hm(R['son'])}"
    misafir = (f'<li><i class="m"></i>PC başında değil varsayımı {_hm(T["misafir"][0])}–{_hm(T["misafir"][1])}</li>'
               if T["misafir"] else "")
    blok_not = ("; PC başında olunmayan blok için ikisinden de o saatlerin geçmiş payı düşüldü" if T["misafir"] else "")
    kpis = [
        ("Odak", f"{x:.0f}<small>dk</small>",
         f"model {lo:.0f}–{hi:.0f}" + (f"\nbu saatte {a:.0f}–{b:.0f}" if R["f"] >= 0.05 and not aksam else "")),
        ("Net aktif", f"{R['aktif']:.0f}<small>dk</small>", f"model {alo:.0f}–{ahi:.0f}"),
        ("Dağılma", f"%{R['dag_pay'] * 100:.0f}", f"model %{dlo * 100:.0f}–{dhi * 100:.0f}"),
        ("Şaşkınlık", _pct(my) if my is not None else "–",
         "tahmin dağılımında\nyüzdelik" if my is not None else "gün başlayınca"),
        ("Geçmişe göre", _pct(gy) if gy is not None else "–",
         (f"{len(past)} günün en iyisi\nbu saatte {best_now['odak']:.0f} dk" if best_now and gy is not None
          else "gün başlayınca")),
    ]
    k_html = "".join(f'<div class="kpi"><h3>{e(h)}</h3><div class="v">{v}</div><div class="f">'
                     + "<br>".join(f'<span class="nw">{e(x_)}</span>' for x_ in f.split("\n")) + "</div></div>"
                     for h, v, f in kpis)
    best_line = (f"Geçmiş {len(past)} günün en iyisi {best['odak']:.0f} dk ({_gun_ad(best['gun'])}). "
                 + ("Bugün onu geçtin." if best and x > best["odak"] else
                    f"Geçmek için {best['odak'] - x:.0f} dk daha." if best else "")) if best else ""
    return f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light"><meta name="robots" content="noindex">
<meta http-equiv="refresh" content="300">
<title>Bugün: model vs ben</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='%232a6fdb'/%3E%3C/svg%3E">
<style>{css}{EK_CSS}</style></head><body>
<header class="top"><span class="brand">CFV · Bugün</span><span class="meta">{e(_tarih(gun))} · güncellendi {e(guncel)} ·
<a href="boyle-devam-edersen.html">Böyle devam edersen →</a></span></header>
<main><div class="page">
<section class="head">
<h1><span class="dot {dot}"></span>{e(cumle(T, R, aksam))}</h1>
<p class="sub">{e(best_line)}</p>
<p class="lede">Tahmin donduruldu: {e(T['uretim'][:16].replace('T', ' '))} · {e(veri)} · sayfa 5 dakikada bir yenilenir</p>
{"".join(f'<p class="lede"><span class="dot warn"></span>Tahmin eksik girdiyle: {e(u)}</p>' for u in T["uyarilar"])}
{f'<p class="lede">{e(T["dogruluk"])}</p>' if T.get("dogruluk") else ""}
</section>
<section class="kpis">{k_html}</section>
<section class="panel"><h2>Birikimli odak <span class="meta">dakika, saat saat</span></h2>
<div class="chart">{svg(T, F, R, past, 1000, 420, 13, "genis")}{svg(T, F, R, past, 400, 300, 12, "dar")}</div>
<ul class="legend"><li><i></i>bugün</li><li><i class="b"></i>model aralığı</li><li><i class="p"></i>en iyi gün</li>
<li><i class="g"></i>geçmiş günler</li>{misafir}</ul>
</section>
<section class="panel"><details><summary>Nasıl hesaplanıyor</summary><div class="body">
<p>Model aralığı: son 7 günün temposu ile LightGBM noktası arasında{blok_not}. Saatlere dağılım geçmiş {e(T['yer'])} günlerinin
saat profilinden.</p>
<p>Şaşkınlık: model aralığının ortasına modelin geçmiş hatalarını ({e(str(T.get('egitim_gun') or ''))} günlük eğitim, zaman sıralı CV)
ekleyip bu saate ölçekledim; gerçek değer o dağılımın hangi yüzdeliğinde. Açık bant %10–90.</p>
<p>Odak: en az 25 dk süren, dağıtıcı payı %10'un altındaki blok (cfv.worktrack_analiz). Net aktif: 1 saatten uzun tek pencere hariç.</p>
</div></details></section>
</div></main>
<footer>cfv-site · gelecek paneli · yalnız sayılar</footer>
</body></html>
"""


# ------------------------------------------------------------------------------------------- ana
def uret(gun: dt.date, simdi: dt.datetime) -> str:
    T = tahmin_oku(tahmin_dir() / "donmus" / f"{gun.isoformat()}.json")
    P = T["panel"]                    # gece dondurması: dondurma anının profili/geçmişi/CV hatası (yoksa güncel dosyalar)
    F = profil(P.get("saat_profili") or verim_dir() / "saat-profili.tsv", T["yer"], T["misafir"])
    cat = wa.Kategorici(wa.load_extra())
    rows = bugun_satirlari(aktivite_path(), gun)
    G = gerceklesen(rows, gun, cat)
    past = gecmis(P.get("gecmis_odak") or tahmin_dir() / "ozellikler.tsv", wa.out_dir() / "odak_bloklari.tsv", gun)
    err = ([g - m for _, g, m in P["cv_odak"]] if P.get("cv_odak") else hatalar(tahmin_dir() / "cv-odak_dk.tsv"))
    if simdi.date() > gun:
        t, aksam = 24.0, True
    elif simdi.date() < gun:
        t, aksam = 0.0, False
    else:
        t = simdi.hour + simdi.minute / 60
        aksam = simdi.hour >= AKSAM_SAAT
    R = hesapla(T, F, G, past, err, t, aksam)
    return sayfa(T, F, R, past, gun, simdi, aksam)


def son_tahmin_gunu(bugun: dt.date) -> dt.date | None:
    """Bugünün tahmini varsa bugün; yoksa en son geçmiş gün (gece yarısı sonrası, yeni tahmin donmadan: dünün sonucu);
    hiç geçmiş yoksa en yakın gelecek gün (akşam donan yarın tahmini: "gün henüz başlamadı")."""
    gunler = []
    for f in (tahmin_dir() / "donmus").glob("*.json"):
        try:
            gunler.append(dt.date.fromisoformat(f.stem))
        except ValueError:
            continue
    gecmis_ = [g for g in gunler if g <= bugun]
    return max(gecmis_) if gecmis_ else min(gunler, default=None)


def yaz(p: Path, text: str):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cfv_site.gelecek")
    ap.add_argument("--gun", help="YYYY-AA-GG (varsayılan bugün)")
    ap.add_argument("--simdi", help="HH:MM (test için)")
    ap.add_argument("--cikti", default=os.environ.get("CFV_GELECEK_CIKTI"))
    a = ap.parse_args(argv)
    now = dt.datetime.now(DEFAULT_TZ)
    gun = dt.date.fromisoformat(a.gun) if a.gun else son_tahmin_gunu(now.date())
    if gun is None:
        print("dondurulmuş tahmin yok", file=sys.stderr)
        return 3
    if a.simdi:
        hh, mm = map(int, a.simdi.split(":"))
        now = dt.datetime.combine(gun, dt.time(hh, mm), DEFAULT_TZ)
    if not (tahmin_dir() / "donmus" / f"{gun.isoformat()}.json").is_file():
        print(f"dondurulmuş tahmin yok: {gun}", file=sys.stderr)
        return 3
    text = uret(gun, now)
    if a.cikti:
        yaz(Path(a.cikti), text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
