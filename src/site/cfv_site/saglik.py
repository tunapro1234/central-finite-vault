"""Sağlık paneli: kilo, kalori/protein, uyku. YALNIZ cfv-site içinde, giriş arkasında (/saglik) sunulur;
gizli linkli statik sayfalara (gelecek/gidis) sağlık verisi KONMAZ (server-cfv, 2026-12-03).

Kaynaklar (salt okunur, yalnız okunur):
    CFV_SITE_DIET  diet.jsonl  (gerçeği /mnt/depo1/cfv/diet/diet.jsonl, cfv-diet yazar)
    CFV_SITE_UYKU  uyku.tsv    (gerçeği /srv/cfv/uyku/uyku.tsv)
Varsayılan: <CFV_DATA>/processed/saglik/{diet.jsonl,uyku.tsv}; serviste CFV_DATA=mock-data → sentetik.

CFV_SITE_REQUIRE_SYNTHETIC=1 iken dosyanın İÇİNDE sentetik işareti yoksa NotSynthetic (503) — gerçek dosyaya
yol çevrilse bile sunulmaz: diet.jsonl'de {"tip": "meta", "synthetic": true} satırı, uyku.tsv'de ilk satır
"# synthetic=1". Gerçek veriye geçiş Tuna onayı + şifre ister.

Serbest metin alanları (yiyecek, not, kilo_not, ogun) hiç okunmaz/basılmaz; yalnız tarih, sayı ve koşul kodu.
kilo_kosul: "kahve_oncesi" ölçümleri ≈ +1.4 kg okur (server-cfv); grafikte ham ve düzeltilmiş (−1.4) ayrı gösterilir.

    python -m cfv_site.saglik sentetik <dizin> [--seed 7] [--bugun YYYY-AA-GG]   # sentetik örnek veri üretir
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import os
import random
from pathlib import Path

from cfv import db
from cfv.timeutil import DEFAULT_TZ
from cfv_site.data import NotSynthetic

KAHVE_FARK = 1.4                                   # kahve_oncesi − standart, kg (server-cfv)
KOSULLAR = ("standart", "kahve_oncesi", "tahmin", "bilinmiyor")
KOSUL_AD = {"standart": "standart", "kahve_oncesi": "kahve öncesi", "tahmin": "tahmin", "bilinmiyor": "koşul yok"}
ARALIKLAR = (30, 90, 365)
AYLAR = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")


# ------------------------------------------------------------------ okuma
def kaynak(env: str, ad: str) -> Path:
    return Path(os.environ.get(env) or db.data_dir() / "processed" / "saglik" / ad)


def _sayi(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _tarih(v) -> str | None:
    try:
        return dt.date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        return None


def diet_oku(p: Path, sentetik_sart: bool) -> dict:
    """→ {"kilo": [{tarih, kg, kosul}], "gun": [{tarih, kcal, bakim_kcal, net_kcal, protein_g, adim}]}."""
    out = {"kilo": [], "gun": []}
    if not p.is_file():
        return out
    sentetik, kilo, gun = False, {}, {}
    for satir in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(satir)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        tip = r.get("tip")
        if tip == "meta":
            sentetik = sentetik or r.get("synthetic") is True
            continue
        t = _tarih(r.get("tarih"))
        if not t:
            continue
        if tip == "tarti":
            kg, kosul = _sayi(r.get("kg")), r.get("kosul")
        elif tip == "gun":
            kg, kosul = _sayi(r.get("kilo_kg")), r.get("kilo_kosul")
            g = {k: _sayi(r.get(k)) for k in ("kcal", "bakim_kcal", "net_kcal", "protein_g", "adim")}
            if g["net_kcal"] is None and g["kcal"] is not None and g["bakim_kcal"] is not None:
                g["net_kcal"] = g["kcal"] - g["bakim_kcal"]
            if any(v is not None for v in g.values()):
                gun[t] = {"tarih": t, **g}
        else:
            continue
        if kg is not None and 20 <= kg <= 300:
            kosul = kosul if kosul in KOSULLAR else "bilinmiyor"
            anahtar = (t, round(kg, 1))
            if anahtar not in kilo or tip == "tarti":    # aynı tartım iki yerde: tarti kaydının koşulu esas
                kilo[anahtar] = {"tarih": t, "kg": round(kg, 2), "kosul": kosul}
    if sentetik_sart and not sentetik:
        raise NotSynthetic(str(p))
    out["kilo"] = sorted(kilo.values(), key=lambda r: (r["tarih"], r["kg"]))
    out["gun"] = sorted(gun.values(), key=lambda r: r["tarih"])
    return out


def uyku_oku(p: Path, sentetik_sart: bool) -> list[dict]:
    """→ [{gece, uyuma, uyanma, sure_sa, guven}]; uyuma/uyanma 'YYYY-AA-GGTHH:MM'."""
    if not p.is_file():
        return []
    satirlar = p.read_text(encoding="utf-8").splitlines()
    sentetik = bool(satirlar) and satirlar[0].replace(" ", "") == "#synthetic=1"
    if sentetik_sart and not sentetik:
        raise NotSynthetic(str(p))
    satirlar = [s for s in satirlar if not s.startswith("#")]
    if not satirlar:
        return []
    bas = satirlar[0].split("\t")
    try:
        i_g, i_u, i_k, i_s = (bas.index(k) for k in ("gece", "uyuma", "uyanma", "süre_sa"))
    except ValueError:
        return []
    i_v = bas.index("güven") if "güven" in bas else None
    out = []
    for s in satirlar[1:]:
        c = s.split("\t")
        if len(c) < len(bas):
            continue
        t, sure = _tarih(c[i_g]), _sayi(c[i_s])
        if not t or sure is None or not 0 < sure < 20:
            continue
        out.append({"gece": t, "uyuma": c[i_u][:16], "uyanma": c[i_k][:16], "sure_sa": sure,
                    "guven": c[i_v] if i_v is not None and c[i_v] in ("düşük", "orta", "yüksek") else "orta"})
    return sorted(out, key=lambda r: r["gece"])


# ------------------------------------------------------------------ hesap
def duzelt(r: dict) -> float:
    return r["kg"] - KAHVE_FARK if r["kosul"] == "kahve_oncesi" else r["kg"]


def _ort(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _saat_dk(s: str) -> int | None:
    try:
        h, m = int(s[11:13]), int(s[14:16])
    except (ValueError, IndexError):
        return None
    return h * 60 + m


def ort_saat(saatler: list[str], kayma: int) -> str | None:
    """Gece yarısını aşan saatlerin ortalaması: kayma dk kadar kaydırıp ortalar (yatış için 18:00 tabanı)."""
    dk = [(x - kayma) % 1440 for x in map(_saat_dk, saatler) if x is not None]
    if not dk:
        return None
    m = round(sum(dk) / len(dk) + kayma) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def topla(bugun: dt.date | None = None, gun: int = 90, sentetik_sart: bool | None = None) -> dict:
    bugun = bugun or dt.datetime.now(DEFAULT_TZ).date()
    if sentetik_sart is None:
        sentetik_sart = os.environ.get("CFV_SITE_REQUIRE_SYNTHETIC") == "1"
    gun = gun if gun in ARALIKLAR else 90
    d0 = (bugun - dt.timedelta(days=gun)).isoformat()
    diet = diet_oku(kaynak("CFV_SITE_DIET", "diet.jsonl"), sentetik_sart)
    uyku = uyku_oku(kaynak("CFV_SITE_UYKU", "uyku.tsv"), sentetik_sart)
    kilo = [r for r in diet["kilo"] if r["tarih"] >= d0]
    kal = [r for r in diet["gun"] if r["tarih"] >= d0]
    uy = [r for r in uyku if r["gece"] >= d0]
    d7, d30 = ((bugun - dt.timedelta(days=k)).isoformat() for k in (7, 30))

    kpi = {}
    gercek = [r for r in diet["kilo"] if r["kosul"] != "tahmin"]
    if gercek:
        son = gercek[-1]
        kpi["kilo"] = {"kg": duzelt(son), "tarih": son["tarih"]}
        once = [r for r in gercek if r["tarih"] <= (dt.date.fromisoformat(son["tarih"]) - dt.timedelta(days=30)).isoformat()]
        kpi["kilo"]["fark30"] = duzelt(son) - duzelt(once[-1]) if once else None
    k7 = [r for r in diet["gun"] if r["tarih"] >= d7]
    if k7:
        kpi["kalori"] = {k: _ort(r[k] for r in k7) for k in ("net_kcal", "kcal", "bakim_kcal", "protein_g")}
        kpi["kalori"]["n"] = len(k7)
    u7 = [r for r in uyku if r["gece"] >= d7]
    if u7:
        kpi["uyku"] = {"sure": _ort(r["sure_sa"] for r in u7), "n": len(u7),
                       "yatis": ort_saat([r["uyuma"] for r in u7], 18 * 60),
                       "kalkis": ort_saat([r["uyanma"] for r in u7], 0)}
    u30 = [r for r in uyku if r["gece"] >= d30]
    if u30:
        kpi.setdefault("uyku", {})["sure30"] = _ort(r["sure_sa"] for r in u30)
    ilk = [r[0]["tarih"] for r in (kilo, kal) if r] + ([uy[0]["gece"]] if uy else [])
    eksen0 = max(dt.date.fromisoformat(d0), dt.date.fromisoformat(min(ilk)) - dt.timedelta(days=1)) if ilk \
        else dt.date.fromisoformat(d0)                  # boş sol alan olmasın; grafikler ortak başlangıçla hizalı
    return {"bugun": bugun, "gun": gun, "d0": eksen0, "kilo": kilo, "kalori": kal,
            "uyku": uy, "kpi": kpi, "sentetik": sentetik_sart}


# ------------------------------------------------------------------ çizim
def _ond(x: float, n: int = 1) -> str:
    s = f"{x:,.{n}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return s


def _isaret(x: float, n: int = 1) -> str:
    return ("+" if x > 0 else "−" if x < 0 else "±") + _ond(abs(x), n)


def _gun_ad(t: str) -> str:
    d = dt.date.fromisoformat(t)
    return f"{d.day} {AYLAR[d.month - 1]}"


def _e(s) -> str:
    return html.escape(str(s), quote=True)


H, SOL, SAG, UST, ALT = 220, 44, 10, 10, 24
GENIS, DAR = 720, 380


class Eksen:
    def __init__(self, d0: dt.date, d1: dt.date, y0: float, y1: float, w: int = GENIS):
        self.d0, self.n, self.w = d0, max(1, (d1 - d0).days), w
        self.y0, self.y1 = y0, (y1 if y1 > y0 else y0 + 1)

    def x(self, t: str) -> float:
        return SOL + (dt.date.fromisoformat(t) - self.d0).days / self.n * (self.w - SOL - SAG)

    def y(self, v: float) -> float:
        return UST + (1 - (v - self.y0) / (self.y1 - self.y0)) * (H - UST - ALT)

    def gun_genislik(self) -> float:
        return (self.w - SOL - SAG) / self.n


def _izgara(e: Eksen, adimlar: list[float], bicim) -> str:
    out = []
    for v in adimlar:
        y = e.y(v)
        out.append(f'<line class="izgara" x1="{SOL}" x2="{e.w - SAG}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text class="eksen" x="{SOL - 6}" y="{y + 4:.1f}" text-anchor="end">{bicim(v)}</text>')
    d1 = e.d0 + dt.timedelta(days=e.n)
    for i, d in enumerate((e.d0, e.d0 + dt.timedelta(days=e.n // 2), d1)):
        a = ("start", "middle", "end")[i]
        out.append(f'<text class="eksen" x="{e.x(d.isoformat()):.1f}" y="{H - 6}" text-anchor="{a}">'
                   f'{_gun_ad(d.isoformat())}</text>')
    return "".join(out)


def _adimlar(y0: float, y1: float, n: int = 4) -> list[float]:
    ham = (y1 - y0) / n
    p = 10 ** math.floor(math.log10(ham)) if ham > 0 else 1
    adim = next(k * p for k in (1, 2, 2.5, 5, 10) if k * p >= ham)
    v, out = math.ceil(y0 / adim) * adim, []
    while v <= y1 + 1e-9:
        out.append(round(v, 6))
        v += adim
    return out


def _cubuk(x: float, y: float, w: float, taban: float, sinif: str, baslik: str) -> str:
    h = taban - y
    if h <= 0 or w <= 0:
        return ""
    r = min(4.0, w / 2, h)
    d = (f"M{x:.1f},{taban:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
         f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{taban:.1f}Z")
    return f'<path class="{sinif}" d="{d}"><title>{_e(baslik)}</title></path>'


def _svg(ic: str, etiket: str, w: int) -> str:
    return (f'<svg class="grafik {"genis" if w == GENIS else "dar"}" viewBox="0 0 {w} {H}" role="img" '
            f'aria-label="{_e(etiket)}">{ic}</svg>')


def iki(fn, *a, **k) -> str:
    """Aynı grafiği masaüstü ve mobil genişliğinde üretir; CSS 640 px'te birini gizler (JS yok)."""
    return fn(*a, w=GENIS, **k) + fn(*a, w=DAR, **k)


def svg_kilo(ctx: dict, w: int = GENIS) -> str:
    rs = ctx["kilo"]
    if not rs:
        return ""
    vals = [r["kg"] for r in rs] + [duzelt(r) for r in rs]
    lo, hi = min(vals), max(vals)
    pay = max(0.4, (hi - lo) * 0.12)
    e = Eksen(ctx["d0"], ctx["bugun"], lo - pay, hi + pay, w)
    ic = [_izgara(e, _adimlar(e.y0, e.y1), lambda v: _ond(v, 0 if v == int(v) else 1))]
    cizgi = [(e.x(r["tarih"]), e.y(duzelt(r))) for r in rs if r["kosul"] != "tahmin"]
    if len(cizgi) > 1:
        ic.append('<polyline class="kilo-cizgi" points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in cizgi) + '"/>')
    for r in rs:
        x, yd = e.x(r["tarih"]), e.y(duzelt(r))
        ad = f'{_gun_ad(r["tarih"])} · {KOSUL_AD[r["kosul"]]}'
        if r["kosul"] == "kahve_oncesi":
            yh = e.y(r["kg"])
            ic.append(f'<line class="kahve-bag" x1="{x:.1f}" x2="{x:.1f}" y1="{yh:.1f}" y2="{yd:.1f}"/>'
                      f'<circle class="nokta-kahve" cx="{x:.1f}" cy="{yh:.1f}" r="4">'
                      f'<title>{_e(ad)}: ham {_ond(r["kg"])} kg</title></circle>')
            ic.append(f'<circle class="nokta-duz" cx="{x:.1f}" cy="{yd:.1f}" r="4.5">'
                      f'<title>{_e(ad)}: düzeltilmiş {_ond(duzelt(r))} kg (−{_ond(KAHVE_FARK)})</title></circle>')
        else:
            sinif = {"standart": "nokta-duz", "tahmin": "nokta-tahmin"}.get(r["kosul"], "nokta-bos")
            ic.append(f'<circle class="{sinif}" cx="{x:.1f}" cy="{yd:.1f}" r="4.5">'
                      f'<title>{_e(ad)}: {_ond(r["kg"])} kg</title></circle>')
    return _svg("".join(ic), "Kilo, düzeltilmiş", w)


def svg_cubuklar(ctx: dict, satirlar: list[dict], anahtar: str, tarih: str, ref: float | None,
                 bicim, baslik, etiket: str, ust_min: float = 0, ref_ad: str = "", w: int = GENIS) -> str:
    rs = [r for r in satirlar if r.get(anahtar) is not None]
    if not rs:
        return ""
    ust = max([ust_min] + [r[anahtar] for r in rs] + [r.get("bakim_kcal") or 0 for r in rs if anahtar == "kcal"])
    e = Eksen(ctx["d0"], ctx["bugun"], 0, ust * 1.08, w)
    gw = e.gun_genislik()
    bw = max(1.0, gw - (2 if gw > 4 else 0.5))
    taban = e.y(0)
    ic = [_izgara(e, _adimlar(0, e.y1)[:-1] if len(_adimlar(0, e.y1)) > 4 else _adimlar(0, e.y1), bicim)]
    for r in rs:
        x = e.x(r[tarih]) - gw / 2 + (gw - bw) / 2
        if x < SOL - 1:
            continue
        ic.append(_cubuk(x, e.y(r[anahtar]), bw, taban, f"cubuk{' soluk' if r.get('guven') == 'düşük' else ''}",
                         baslik(r)))
        if anahtar == "kcal" and r.get("bakim_kcal"):
            yb = e.y(r["bakim_kcal"])
            ic.append(f'<line class="bakim" x1="{x - 1:.1f}" x2="{x + bw + 1:.1f}" y1="{yb:.1f}" y2="{yb:.1f}"/>')
    if ref is not None:
        y = e.y(ref)
        ic.append(f'<line class="ref" x1="{SOL}" x2="{w - SAG}" y1="{y:.1f}" y2="{y:.1f}"><title>{_e(ref_ad)}</title></line>')
    return _svg("".join(ic), etiket, w)


def _kpi(deger: str, birim: str, ad: str, alt: str = "") -> str:
    return (f'<div class="kpi"><div class="kpi-ad">{_e(ad)}</div><div class="kpi-deger">{deger}'
            f'<small>{_e(birim)}</small></div>{f"<div class=kpi-alt>{alt}</div>" if alt else ""}</div>')


def _gosterge(*parcalar: tuple[str, str]) -> str:
    return '<div class="gosterge">' + "".join(
        f'<span><i class="{s}"></i>{_e(a)}</span>' for s, a in parcalar) + "</div>"


def sayfa(ctx: dict) -> str:
    k = ctx["kpi"]
    kpis = []
    if "kilo" in k:
        f = k["kilo"]["fark30"]
        kpis.append(_kpi(_ond(k["kilo"]["kg"]), "kg", "Kilo",
                         (f"30 günde {_isaret(f)} kg · " if f is not None else "") + _gun_ad(k["kilo"]["tarih"])))
    if "kalori" in k and k["kalori"].get("net_kcal") is not None:
        kk = k["kalori"]
        alt = " · ".join(p for p in (
            f"alım {_ond(kk['kcal'], 0)}" if kk["kcal"] is not None else "",
            f"bakım {_ond(kk['bakim_kcal'], 0)}" if kk["bakim_kcal"] is not None else "") if p)
        kpis.append(_kpi(_isaret(kk["net_kcal"], 0), "kcal/gün", f"Net kalori · son {kk['n']} gün", alt))
    if "kalori" in k and k["kalori"].get("protein_g") is not None:
        kpis.append(_kpi(_ond(k["kalori"]["protein_g"], 0), "g/gün", f"Protein · son {k['kalori']['n']} gün"))
    if k.get("uyku", {}).get("sure") is not None:
        u = k["uyku"]
        alt = " · ".join(p for p in (f"yatış {u['yatis']}" if u.get("yatis") else "",
                                     f"kalkış {u['kalkis']}" if u.get("kalkis") else "") if p)
        kpis.append(_kpi(_ond(u["sure"]), "sa", f"Uyku · son {u['n']} gece", alt))

    araliklar = " ".join(
        f'<a href="/saglik?gun={g}"{" class=on aria-current=page" if g == ctx["gun"] else ""}>{g} gün</a>'
        for g in ARALIKLAR)
    bolum = []
    kilo = iki(svg_kilo, ctx)
    if kilo:
        satir = "".join(
            f'<tr><td>{_gun_ad(r["tarih"])}</td><td>{KOSUL_AD[r["kosul"]]}</td><td>{_ond(r["kg"])}</td>'
            f'<td>{_ond(duzelt(r))}</td></tr>' for r in reversed(ctx["kilo"]))
        bolum.append(
            f'<section><h2>Kilo</h2><p class="not">Kahve öncesi tartımlar yaklaşık {_ond(KAHVE_FARK)} kg fazla okur; '
            f'çizgi düzeltilmiş değerden geçer.</p>'
            + _gosterge(("i-duz", "standart / düzeltilmiş"), ("i-kahve", "kahve öncesi, ham"),
                        ("i-tahmin", "tahmin")) + kilo
            + f'<details><summary>Ölçümler</summary><table><thead><tr><th>Gün</th><th>Koşul</th><th>Ham kg</th>'
              f'<th>Düzeltilmiş</th></tr></thead><tbody>{satir}</tbody></table></details></section>')
    kal = iki(svg_cubuklar, ctx, ctx["kalori"], "kcal", "tarih", None, lambda v: _ond(v, 0),
                       lambda r: f'{_gun_ad(r["tarih"])}: {_ond(r["kcal"], 0)} kcal'
                                 + (f' · bakım {_ond(r["bakim_kcal"], 0)}' if r.get("bakim_kcal") else "")
                                 + (f' · net {_isaret(r["net_kcal"], 0)}' if r.get("net_kcal") is not None else ""),
                       "Günlük kalori")
    if kal:
        prot = iki(svg_cubuklar, ctx, ctx["kalori"], "protein_g", "tarih", None, lambda v: _ond(v, 0),
                            lambda r: f'{_gun_ad(r["tarih"])}: {_ond(r["protein_g"], 0)} g protein', "Günlük protein")
        bolum.append('<section><h2>Kalori</h2>' + _gosterge(("i-cubuk", "alınan kcal"), ("i-bakim", "bakım"))
                     + kal + (f'<h3>Protein, g</h3>{prot}' if prot else "") + "</section>")
    uy = iki(svg_cubuklar, ctx, ctx["uyku"], "sure_sa", "gece", 7.0, lambda v: _ond(v, 0),
                      lambda r: f'{_gun_ad(r["gece"])} gecesi: {_ond(r["sure_sa"])} sa '
                                f'({r["uyuma"][11:]}–{r["uyanma"][11:]}, güven {r["guven"]})',
                      "Gece uyku süresi", ust_min=9, ref_ad="7 saat")
    if uy:
        bolum.append('<section><h2>Uyku</h2>' + _gosterge(("i-cubuk", "süre, sa"), ("i-soluk", "düşük güven"), ("i-ref", "7 sa"))
                     + uy + "</section>")
    if not bolum:
        bolum.append('<section><p class="not">Bu aralıkta sağlık verisi yok.</p></section>')
    etiket = '<span class="tag">örnek veri</span>' if ctx["sentetik"] else ""
    return f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>CFV sağlık</title><link rel="stylesheet" href="/static/saglik.css"></head><body>
<header class="ust"><a class="marka" href="/">CFV</a><span class="bas">Sağlık</span>{etiket}
<nav class="aralik" aria-label="Aralık">{araliklar}</nav></header>
<main><div class="kpis">{"".join(kpis)}</div>{"".join(bolum)}
<p class="not dip">Yalnız sayı ve koşul kodu; yemek adı ve notlar gösterilmez.</p></main></body></html>"""


# ------------------------------------------------------------------ sentetik örnek veri
def sentetik_uret(dizin: Path, seed: int = 7, bugun: dt.date | None = None, gun: int = 120) -> None:
    """Gerçek veriyle ilgisi olmayan, rastgele örnek diet.jsonl + uyku.tsv (içlerinde sentetik işareti)."""
    rng = random.Random(seed)
    bugun = bugun or dt.datetime.now(DEFAULT_TZ).date()
    dizin.mkdir(parents=True, exist_ok=True)
    diet = [{"tip": "meta", "synthetic": True, "uretici": "cfv_site.saglik@1"}]
    kg = 80.0
    uyku = ["# synthetic=1", "gece\tuyuma\tuyanma\tsüre_sa\tson_sinyal_türü\tilk_sinyal_türü\tgüven"]
    for i in range(gun, 0, -1):
        d = bugun - dt.timedelta(days=i)
        kg += rng.gauss(-0.02, 0.15)
        if rng.random() < 0.18:
            kosul = rng.choices(["kahve_oncesi", "standart", "tahmin"], [5, 3, 1])[0]
            olcum = kg + (KAHVE_FARK if kosul == "kahve_oncesi" else 0) + rng.gauss(0, 0.2)
            diet.append({"tip": "tarti", "tarih": d.isoformat(), "kg": round(olcum, 1), "kosul": kosul, "not": ""})
        if i <= 45 and rng.random() < 0.8:
            bakim = round(2300 + rng.gauss(0, 120))
            kcal = round(max(900, rng.gauss(2000, 350)))
            diet.append({"tip": "gun", "tarih": d.isoformat(), "kcal": kcal, "bakim_kcal": bakim,
                         "net_kcal": kcal - bakim, "protein_g": round(max(40, rng.gauss(110, 25))),
                         "adim": round(max(1000, rng.gauss(7000, 2500))), "kilo_kg": None, "kilo_kosul": None,
                         "not": "", "kilo_not": ""})
        if rng.random() < 0.92:
            yat = dt.datetime.combine(d, dt.time(23)) + dt.timedelta(minutes=rng.gauss(90, 50))
            sure = max(3.5, rng.gauss(7.0, 1.0))
            kalk = yat + dt.timedelta(hours=sure)
            uyku.append(f"{d.isoformat()}\t{yat:%Y-%m-%dT%H:%M}\t{kalk:%Y-%m-%dT%H:%M}\t{sure:.2f}\twa\twa\t"
                        + rng.choices(["orta", "düşük", "yüksek"], [6, 3, 1])[0])
    (dizin / "diet.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in diet), encoding="utf-8")
    (dizin / "uyku.tsv").write_text("\n".join(uyku) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sağlık paneli yardımcıları")
    alt = ap.add_subparsers(dest="komut", required=True)
    s = alt.add_parser("sentetik", help="sentetik örnek veri üret")
    s.add_argument("dizin", type=Path)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--bugun", type=dt.date.fromisoformat)
    a = ap.parse_args(argv)
    sentetik_uret(a.dizin, a.seed, a.bugun)
    print(a.dizin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
