"""Gelecek paneli 2: "Böyle devam edersen" — statik sayfa (JS yok; dosya.tunapro.xyz sandbox'ı).

    python -m cfv_site.gidis [--cikti yol.html] [--bugun 2026-12-05]

Girdiler (hepsi salt okunur, yalnız sayı/kategori okunur):
  haftalık + günlük kategori dk   $CFV_DATA/processed/worktrack/{haftalik,kategori_gunluk,gunluk}.tsv (gece 05:35 tazelenir)
  zihin (prompt dikkat süresi)    $CFV_ZIHIN/gunluk.tsv  — yalnız *_dk sütunları; tema/sebep metni OKUNMAZ.
                                  dosya yoksa o bölümler gizlenir.
  son model tahmini               $CFV_TAHMIN/donmus/<en son>.json (nokta + CV hatası)
  yer                             $CFV_KONUM/gunler.tsv (yalnız karar sütunu)
Çıktıda pencere başlığı, mesaj, prompt ya da kişi adı YOK. SAĞLIK/RUH HALİ verisi (uyku, kilo, kalori, sinir skoru) bu
gizli linkli statik sayfaya KONMAZ ve okunmaz bile (server-cfv, 2026-12-04): o paneller yalnız cfv.tunapro.xyz'de giriş arkasında.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

from cfv import worktrack_analiz as wa

from . import gelecek as gl

e = html.escape
# kategori grupları: sabit sıra + sabit renk. PLAN §5: tek vurgu (agent = senin işin) + koyudan açığa griler; renkler
# gelecek_stil/stil.css :root değişkenleri (hex yalnız orada, tokens.css ile aynı). SVG'de style="fill:…" ile kullanılır.
GRUPLAR = [
    ("agent", "Agent + terminal", {"agent", "terminal"}, "var(--accent)"),
    ("video", "Video", {"video"}, "var(--text-2)"),
    ("iletisim", "İletişim", {"iletisim", "toplanti"}, "var(--muted)"),
    ("web", "Web", {"web-diger", "web-bos", "arama", "alisveris"}, "var(--gri-orta)"),
    ("sosyal", "Sosyal + oyun", {"sosyal", "oyun"}, "var(--kat-diger)"),
    ("diger", "Diğer", set(), "var(--surface-3)"),
]
KOYU_ZEMIN = {"agent", "video"}          # üstündeki yüzde yazısı beyaz
RENK = {g: r for g, _, _, r in GRUPLAR}
AD = {g: a for g, a, _, _ in GRUPLAR}
# zihin: agentlarla konuşurken (prompt dikkat süresi) — dk sütunları
ZIHIN = [("ogrenme", "Öğrenme + ders", ("ogrenme_dk", "ders_dk")), ("uretim", "Üretim", ("uretim_dk",)),
         ("operasyon", "Operasyon", ("operasyon_dk",)), ("review", "Review", ("review_dk",)),
         ("burokrasi", "Bürokrasi", ("burokrasi_dk",)), ("meta", "Meta", ("meta_dk",))]
# hedefe hizalı odak (/srv/cfv/hedefler.md taslağı, server-cfv 2026-12-04). Odak bloğu baskın kategorisine göre:
#   PC'de doğrudan hedef işi olan kategoriler → o kova; agent/terminal/ai blokları → o günün prompt dikkat payıyla
#   (zihin: öğrenme, ders, üretim, operasyon; review/bürokrasi/meta/kişisel hizasız) bölünür; diğerleri hizasız.
#   Operasyon (server-cfv kararı 2026-12-03, Tuna değiştirebilir): Probot üretim operasyonu (baskı, stok, plaket, teslim)
#   hizalı = hedef 3; sunucu/agent bakımı ve altyapı hedef dışı (meta). Ayrım prompt etiketinin AGENT KÖKÜYLE yapılır
#   (zihin/.ara/etiketli.jsonl: yalnız gun, kova, kok, dk okunur; metin alanları okunmaz). Kökü ikisine de uymayan ya da
#   etiket dosyası yoksa operasyon "yarı hizalı": ayrı çubuk, hizalı toplama KATILMAZ.
HEDEF_KOVA = [("ogrenme", "Öğrenme", "var(--kat-ogrenme)"), ("ders", "Ders", "var(--kat-ders)"),
              ("uretim", "Üretim (Probot, projeler)", "var(--kat-uretim)"),
              ("operasyon", "Probot operasyonu (baskı, stok, teslim)", "var(--kat-operasyon)")]
HIZASIZ_RENK, BILINMEZ_RENK = "var(--border-strong)", "var(--border)"
YARI = ("yari", "Yarı hizalı (operasyon, ayrılamadı)")
YARI_DOLGU = "repeating-linear-gradient(135deg,var(--kat-operasyon) 0 3px,var(--bg) 3px 6px)"  # HTML; SVG'de <pattern>
# agentlarla konuşurken: hedefe hizalı kovalar vurgu, gerisi gri
ZIHIN_VURGU = {"ogrenme", "uretim", "operasyon"}
OPS_PROBOT = re.compile(r"^(probot|server-3dprinter|3dprinter|sticker|uretim|kitap)(\b|-|$)")
OPS_ALTYAPI = re.compile(r"^(server-|blueprint|bp\b|bp-|bptest|worktrack|usage|gitea|tuck|op-main|dizin:|cfv|akis|phone$)")
PC_HEDEF = {"is-probot": "uretim", "cad-3d": "uretim"}
AGENT_BLOK = {"agent", "terminal", "ai"}
ZIHIN_HIZA = {"ogrenme": ("ogrenme_dk",), "ders": ("ders_dk",), "uretim": ("uretim_dk",), "operasyon": ("operasyon_dk",)}
ZIHIN_TUM = ("ogrenme_dk", "ders_dk", "uretim_dk", "operasyon_dk", "review_dk", "burokrasi_dk", "kisisel_dk", "meta_dk")
UFUK = (30, 90, 365)
SIM = 4000
SENARYO_ODAK = "Aktif sürenin %5'i daha odak olsa"
YER_RENK = {"EV": "var(--accent)", "OKUL": "var(--kat-operasyon)"}
YER_YOK_RENK = "var(--kat-diger)"


def grup(kat: str) -> str:
    for g, _, kats, _ in GRUPLAR:
        if kat in kats:
            return g
    return "diger"


def _p(ad: str, vars_: str) -> Path:
    return Path(os.environ.get(ad, vars_))


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


# ------------------------------------------------------------------------------------------- veri
HAFTA_MIN_GUN, HAFTA_MIN_DK_GUN = 3, 240


def haftalik(p: Path, gunler: list[str] | None = None) -> tuple[list[dict], int]:
    """ISO hafta → grup payları (0–1) + toplam dk + kayıtlı gün sayısı. Seyrek kayıtlı haftalar (3 günden az ya da
    günde ortalama 4 saatten az) atılır: birkaç dakikalık kayıt payı uçurur. Dönüş: (haftalar, atılan sayısı)."""
    h: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for r in gl._tsv(p):
        h[r["hafta"]][grup(r["kategori"])] += float(r["dk"])
    ng: dict[str, int] = defaultdict(int)
    for d in gunler or []:
        y, w, _ = dt.date.fromisoformat(d).isocalendar()
        ng[f"{y}-W{w:02d}"] += 1
    out, atilan = [], 0
    for w in sorted(h):
        top = sum(h[w].values()) or 1.0
        n_gun = ng.get(w, 7) if gunler is not None else 7
        if n_gun < HAFTA_MIN_GUN or top / max(n_gun, 1) < HAFTA_MIN_DK_GUN:
            atilan += 1
            continue
        y, n = int(w[:4]), int(w.split("W")[1])
        out.append({"hafta": w, "bas": dt.date.fromisocalendar(y, n, 1), "dk": top, "gun": n_gun,
                    "pay": {g: h[w].get(g, 0.0) / top for g, *_ in GRUPLAR}})
    return out, atilan


def gunluk_kat(p: Path) -> dict[str, dict[str, float]]:
    d: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in gl._tsv(p):
        d[r["gun"]][grup(r["kategori"])] += float(r["dk"])
    return d


def zihin_oku(p: Path) -> dict[str, dict]:
    if not p.is_file():
        return {}
    out = {}
    for r in gl._tsv(p):
        z = {k: sum(_f(r.get(c)) or 0.0 for c in cols) for k, _, cols in ZIHIN}
        out[r["tarih"]] = z
    return out


def operasyon_bolumu(p: Path) -> dict[str, dict[str, float]]:
    """Gün → OPERASYON prompt dakikasının agent köküne göre payları {probot, altyapi, belirsiz}.
    Yalnız gun/kova/kok/dk alanları kullanılır; satırın geri kalanı (metin vb.) tutulmaz."""
    if not p.is_file():
        return {}
    dk: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    with p.open(encoding="utf-8") as fh:
        for satir in fh:
            if '"OPERASYON"' not in satir:
                continue
            try:
                r = json.loads(satir)
            except ValueError:
                continue
            if r.get("kova") != "OPERASYON" or not r.get("gun"):
                continue
            kok, sure = str(r.get("kok") or ""), float(r.get("dk") or 0.0)
            sinif = "probot" if OPS_PROBOT.match(kok) else "altyapi" if OPS_ALTYAPI.match(kok) else "belirsiz"
            dk[r["gun"]][sinif] += sure
    out = {}
    for g, t in dk.items():
        top = sum(t.values())
        if top > 0:
            out[g] = {k: t.get(k, 0.0) / top for k in ("probot", "altyapi", "belirsiz")}
    return out


def zihin_paylari(p: Path, ops: dict[str, dict[str, float]] | None = None) -> dict[str, dict[str, float]]:
    """Gün → hedef kovası payı (prompt dikkat süresi içinde). Prompt yoksa gün yok.
    Operasyon payı ops ile bölünür: probot → "operasyon" (hizalı), altyapı → pay dışı (hedef dışı), belirsiz → "yari".
    O gün için bölüm yoksa operasyonun tamamı "yari"."""
    if not p.is_file():
        return {}
    ops = ops or {}
    out = {}
    for r in gl._tsv(p):
        top = sum(_f(r.get(c)) or 0.0 for c in ZIHIN_TUM)
        if top <= 0:
            continue
        z = {k: sum(_f(r.get(c)) or 0.0 for c in cols) / top for k, cols in ZIHIN_HIZA.items()}
        op, b = z.pop("operasyon"), ops.get(r["tarih"])
        z["operasyon"], z["yari"] = (op * b["probot"], op * b["belirsiz"]) if b else (0.0, op)
        out[r["tarih"]] = z
    return out


def hizali_odak(bloklar: Path, paylar: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """Gün → {kova: dk, 'yari': dk, 'hizasiz': dk, 'bilinmez': dk}. 'bilinmez' = o gün prompt kaydı olmayan agent odağı;
    'yari' hizalı toplama katılmaz (çağıran HEDEF_KOVA anahtarlarını toplar)."""
    out: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in gl._tsv(bloklar) if bloklar.is_file() else []:
        if r.get("tur") != "tespit":
            continue
        g, dk, kat = r["gun"], float(r["aktif_dk"]), r.get("baskin", "")
        if kat in PC_HEDEF:
            out[g][PC_HEDEF[kat]] += dk
        elif kat in AGENT_BLOK:
            if g not in paylar:
                out[g]["bilinmez"] += dk
                continue
            hz = 0.0
            for k, pay in paylar[g].items():
                out[g][k] += dk * pay
                hz += pay
            out[g]["hizasiz"] += dk * (1 - hz)
        else:
            out[g]["hizasiz"] += dk
    return out


def tempo(gunler: dict[str, dict], son: str, n: int, anahtarlar) -> tuple[dict[str, float], int]:
    """Son n takvim gününde VERİSİ OLAN günlerin günlük ortalaması (kayıt boşluğu sıfır sayılmaz)."""
    s = dt.date.fromisoformat(son)
    pencere = [(s - dt.timedelta(days=k)).isoformat() for k in range(n)]
    var = [d for d in pencere if d in gunler]
    if not var:
        return {k: 0.0 for k in anahtarlar}, 0
    return {k: sum(gunler[d].get(k, 0.0) for d in var) / len(var) for k in anahtarlar}, len(var)


def odak_gunleri(p: Path) -> dict[str, dict]:
    out = {}
    for r in gl._tsv(p):
        akt = float(r["aktif_dk"]) - float(r.get("uzun_tek_pencere_dk") or 0)
        if akt < 60:                      # kısmi kayıt günü (model.py ile aynı eşik)
            continue
        out[r["gun"]] = {"odak": float(r["odak_dk"]), "aktif": akt, "dag": float(r.get("dagitici_dk") or 0)}
    return out


def en_iyi_hafta(gunler: dict[str, dict]) -> list[str]:
    """Odak toplamı en yüksek 7 ardışık takvim günü (en az 5'inde veri olan)."""
    if not gunler:
        return []
    ds = sorted(gunler)
    a, b = dt.date.fromisoformat(ds[0]), dt.date.fromisoformat(ds[-1])
    best, best_s = [], -1.0
    g = a
    while g <= b:
        w = [(g + dt.timedelta(days=k)).isoformat() for k in range(7)]
        w = [d for d in w if d in gunler]
        if len(w) >= 5:
            s = sum(gunler[d]["odak"] for d in w) / len(w)
            if s > best_s:
                best, best_s = w, s
        g += dt.timedelta(days=1)
    return best


def son_tahmin(donmus: Path) -> dict | None:
    fs = sorted(donmus.glob("*.json")) if donmus.is_dir() else []
    if not fs:
        return None
    d = json.loads(fs[-1].read_text())
    nokta = d["hedefler"]["odak_dk"]["nokta"]
    cv = (d.get("panel") or {}).get("cv_odak")
    if cv:
        err = [g - m for _, g, m in cv]
    else:
        p = donmus.parent / "cv-odak_dk.tsv"
        err = gl.hatalar(p) if p.is_file() else []
    yontem = ((d.get("birincil") or {}).get("yontem") or {}).get("odak_dk")
    ad = {"son7": "Tahmin (son 7 gün)", "dun": "Tahmin (dün)", "son_gozlem": "Tahmin (son gözlem)"}.get(yontem, "Model")
    return {"gun": d["hedef"], "nokta": nokta, "err": err, "not": gl.dogruluk_notu(d), "ad": ad} if err else None


def yelpaze(gunler: dict[str, dict], son: str, model: dict | None, seed: int) -> list[dict]:
    """30 günlük odak toplamı (saat) için bootstrap senaryoları → p10/p50/p90."""
    rng = random.Random(seed)
    s = dt.date.fromisoformat(son)

    def pencere(n):
        return [gunler[d] for d in ((s - dt.timedelta(days=k)).isoformat() for k in range(n)) if d in gunler]

    son30, son7 = pencere(30), pencere(7)
    iyi = [gunler[d] for d in en_iyi_hafta(gunler)]
    sen = []
    if model:
        sen.append((model.get("ad", "Model"), f"son tahmin {model['nokta']:.0f} dk/gün + geçmiş hatası",
                    lambda: max(0.0, model["nokta"] + rng.choice(model["err"]))))
    if son30:
        sen.append(("Son 30 gün gibi", f"{len(son30)} günden örnekleme", lambda: rng.choice(son30)["odak"]))
    if son7:
        sen.append(("Son 7 gün gibi", f"{len(son7)} günden örnekleme", lambda: rng.choice(son7)["odak"]))
    if iyi:
        bas = min(d for d in en_iyi_hafta(gunler))
        sen.append(("En iyi haftan gibi", f"{gl._gun_ad(bas)} haftası", lambda: rng.choice(iyi)["odak"]))
    if son30:
        sen.append((SENARYO_ODAK, "son 30 gün + aktif sürenin %5'i, üst sınır",
                    lambda: (lambda g: g["odak"] + 0.05 * g["aktif"])(rng.choice(son30))))
    out = []
    for ad, alt, cek in sen:
        top = sorted(sum(cek() for _ in range(30)) / 60 for _ in range(SIM))
        out.append({"ad": ad, "alt": alt, "p10": gl.nicelik(top, .1), "p50": gl.nicelik(top, .5),
                    "p90": gl.nicelik(top, .9)})
    return out


# ------------------------------------------------------------------------------------------- çizim
def svg_hafta(H: list[dict], W: int, Hh: int, fs: int, cls: str) -> str:
    L, R, T, B = 8, 8, 6, fs * 3 + 8
    n = len(H)
    gap = 2 if W < 600 else 3
    bw = (W - L - R) / n
    o = [f'<svg class="{cls}" viewBox="0 0 {W} {Hh}" role="img" aria-label="haftalık kategori payları" '
         f'style="font-size:{fs}px">']
    ih = Hh - T - B
    for i, h in enumerate(H):
        x = L + i * bw + gap / 2
        y = T + ih
        for g, *_ in GRUPLAR:
            hh = h["pay"][g] * ih
            if hh <= 0:
                continue
            y -= hh
            o.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw - gap:.1f}" height="{max(hh - 2, 0.5):.1f}" '
                     f'style="fill:{RENK[g]}"><title>{e(h["hafta"])} ({h["gun"]} gün) · {e(AD[g])} %{h["pay"][g] * 100:.0f} '
                     f'({h["dk"] * h["pay"][g] / 60:.1f} sa)</title></rect>')
            if hh >= fs * 1.6 and bw - gap >= fs * 2.6:
                tc = "var(--bg)" if g in KOYU_ZEMIN else "var(--text)"
                o.append(f'<text x="{x + (bw - gap) / 2:.1f}" y="{y + hh / 2 + fs * .35:.1f}" text-anchor="middle" '
                         f'style="fill:{tc};font-variant-numeric:tabular-nums">{h["pay"][g] * 100:.0f}</text>')
        lab = f'{h["bas"].day} {gl.AYLAR[h["bas"].month - 1][:3]}'
        if W >= 600 or i % 2 == (n - 1) % 2:
            o.append(f'<text class="axis" x="{x + (bw - gap) / 2:.1f}" y="{Hh - B + fs + 4}" text-anchor="middle">'
                     f'{e(lab)}</text>')
            if h["gun"] < 7:
                o.append(f'<text class="axis" x="{x + (bw - gap) / 2:.1f}" y="{Hh - B + fs * 2 + 6}" '
                         f'text-anchor="middle">{h["gun"]} gün</text>')
    o.append("</svg>")
    return "".join(o)


def svg_gunler(D: list[dict], W: int, fs: int, cls: str) -> str:
    """Gün gün odak dk (yer rengi). Uyku/sinir burada YOK (sağlık verisi: yalnız giriş arkasındaki panelde)."""
    L, R = fs * 3.2, 8
    rows = [("odak", "Odak dk", 160, None)]
    rows = [r for r in rows if any(d.get(r[0]) is not None for d in D)]
    gapy = fs * 1.6
    Hh = int(sum(r[2] for r in rows) + gapy * len(rows) + fs * 2 + 6)
    n = len(D)
    bw = (W - L - R) / n
    o = [f'<svg class="{cls}" viewBox="0 0 {W} {Hh}" role="img" aria-label="gün gün odak" '
         f'style="font-size:{fs}px">']
    y0 = 0.0
    for key, ad, h, ust in rows:
        y0 += gapy
        vals = [d.get(key) for d in D if d.get(key) is not None]
        top = ust or max(vals + [1.0])
        top = max(top, 1.0)
        o.append(f'<text class="axis" x="0" y="{y0 - fs * .45:.1f}" style="font-weight:600;fill:var(--text-2)">{e(ad)}</text>')
        o.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y0 + h:.1f}" y2="{y0 + h:.1f}"/>')
        o.append(f'<text class="axis" x="{L - 6}" y="{y0 + fs * .8:.1f}" text-anchor="end">{top:.0f}</text>')
        o.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y0:.1f}" y2="{y0:.1f}" stroke-dasharray="2 3"/>')
        for i, d in enumerate(D):
            v = d.get(key)
            if v is None:
                continue
            x = L + i * bw
            tip = f'{gl._gun_ad(d["gun"])}: {v:.0f} dk · {d.get("yer") or "?"}'
            bh = max(min(v, top) / top * h, 1.0)
            c = YER_RENK.get(d.get("yer") or "", YER_YOK_RENK)
            o.append(f'<rect x="{x + 1:.1f}" y="{y0 + h - bh:.1f}" width="{max(bw - 2, 1):.1f}" height="{bh:.1f}" '
                     f'rx="{min(2, bw / 4):.1f}" style="fill:{c}"><title>{e(tip)}</title></rect>')
        y0 += h
    # x etiketleri: pazartesiler
    for i, d in enumerate(D):
        g = dt.date.fromisoformat(d["gun"])
        if g.weekday() == 0 and (W >= 600 or (i // 7) % 2 == 0):
            o.append(f'<text class="axis" x="{L + i * bw:.1f}" y="{Hh - 4}">{g.day} {gl.AYLAR[g.month - 1][:3]}</text>')
    o.append("</svg>")
    return "".join(o)


def svg_hizali(D: list[dict], W: int, Hh: int, fs: int, cls: str) -> str:
    """Gün gün odak, hedef kovalarına bölünmüş yığılı sütun (alttan: öğrenme, ders, üretim, operasyon, hizasız, bilinmez)."""
    L, R, T, B = fs * 3.2, 8, fs, fs * 2
    n = len(D)
    bw = (W - L - R) / n
    sira = [(k, a, r) for k, a, r in HEDEF_KOVA] + [(YARI[0], YARI[1], f"url(#yari-{cls})"),
                                                    ("hizasiz", "Hedef dışı odak", HIZASIZ_RENK),
                                                    ("bilinmez", "Prompt kaydı yok", BILINMEZ_RENK)]
    top = max([sum((d.get("hz") or {}).values()) for d in D] + [60.0])
    ih = Hh - T - B
    o = [f'<svg class="{cls}" viewBox="0 0 {W} {Hh}" role="img" aria-label="gün gün hedefe hizalı odak" '
         f'style="font-size:{fs}px">',
         f'<defs><pattern id="yari-{cls}" width="6" height="6" patternUnits="userSpaceOnUse" '
         f'patternTransform="rotate(45)"><rect width="6" height="6" style="fill:var(--bg)"/>'
         f'<rect width="3" height="6" style="fill:var(--kat-operasyon)"/></pattern></defs>',
         f'<line class="grid" x1="{L}" x2="{W - R}" y1="{T + ih:.1f}" y2="{T + ih:.1f}"/>',
         f'<line class="grid" x1="{L}" x2="{W - R}" y1="{T}" y2="{T}" stroke-dasharray="2 3"/>',
         f'<text class="axis" x="{L - 6}" y="{T + fs * .35:.1f}" text-anchor="end">{top:.0f}</text>',
         f'<text class="axis" x="{L - 6}" y="{T + ih:.1f}" text-anchor="end">0</text>']
    for i, d in enumerate(D):
        hz = d.get("hz") or {}
        x, y = L + i * bw, T + ih
        hiz = sum(hz.get(k, 0) for k, *_ in HEDEF_KOVA)
        tum = sum(hz.values())
        for k, a, r in sira:
            v = hz.get(k, 0.0)
            if v <= 0:
                continue
            hh = v / top * ih
            y -= hh
            o.append(f'<rect x="{x + 1:.1f}" y="{y:.1f}" width="{max(bw - 2, 1):.1f}" height="{max(hh - 1, .5):.1f}" '
                     f'style="fill:{r}"><title>{e(gl._gun_ad(d["gun"]))} · {e(a)} {v:.0f} dk · hizalı {hiz:.0f}/{tum:.0f} dk'
                     f'</title></rect>')
        g = dt.date.fromisoformat(d["gun"])
        if g.weekday() == 0 and (W >= 600 or (i // 7) % 2 == 0):
            o.append(f'<text class="axis" x="{x:.1f}" y="{Hh - 4}">{g.day} {gl.AYLAR[g.month - 1][:3]}</text>')
    o.append("</svg>")
    return "".join(o)


def bar_satirlari(satirlar: list[tuple[str, str, float, float | None]], olcek: float, birim: str) -> str:
    """HTML yatay çubuk: (ad, renk, değer, ikinci-değer-imi). Mobilde kendiliğinden daralır."""
    o = ['<ul class="hbar">']
    for ad, renk, v, v2 in satirlar:
        w = 100 * v / olcek if olcek else 0
        im = (f'<i class="im" style="left:{min(100, 100 * v2 / olcek):.1f}%" title="son 7 gün temposu: {v2:.0f} {birim}"></i>'
              if v2 is not None and olcek else "")
        o.append(f'<li><span class="ad">{e(ad)}</span><span class="iz"><b style="width:{w:.1f}%;background:{renk}"></b>'
                 f'{im}</span><span class="deg">{_n(v)} {birim}'
                 + (f'<small>son 7: {_n(v2)}</small>' if v2 is not None else "") + "</span></li>")
    o.append("</ul>")
    return "".join(o)


def yelpaze_html(Y: list[dict]) -> str:
    if not Y:
        return ""
    ust = max(y["p90"] for y in Y) * 1.08
    o = ['<ul class="fan">']
    for y in Y:
        a, m, b = (100 * y[k] / ust for k in ("p10", "p50", "p90"))
        o.append(f'<li><span class="ad">{e(y["ad"])}<small>{e(y["alt"])}</small></span>'
                 f'<span class="iz"><b style="left:{a:.1f}%;width:{b - a:.1f}%"></b><i style="left:{m:.1f}%"></i></span>'
                 f'<span class="deg">{y["p50"]:.0f} sa<small>{y["p10"]:.0f}–{y["p90"]:.0f}</small></span></li>')
    o.append("</ul>")
    return "".join(o)


EK_CSS = """
.chart svg.dar{display:none}@media (max-width:640px){.chart svg.genis{display:none}.chart svg.dar{display:block}}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:13.5px;color:var(--muted);margin:0;padding:0;list-style:none}
.legend li{display:flex;align-items:center;gap:7px}.legend i{display:inline-block;width:11px;height:11px;border-radius:3px}
.hbar,.fan{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:12px}
.hbar li,.fan li{display:grid;grid-template-columns:150px 1fr 96px;align-items:center;gap:14px}
.hbar .ad,.fan .ad{font-size:14.5px}.fan .ad small,.hbar .deg small,.fan .deg small{display:block;color:var(--muted);font-size:12.5px}
.hbar .iz,.fan .iz{position:relative;height:14px;background:var(--surface-2);border-radius:4px}
.hbar .iz b{position:absolute;left:0;top:0;bottom:0;border-radius:4px}
.hbar .iz .im{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--text);margin-left:-1px}
.fan .iz b{position:absolute;top:0;bottom:0;background:var(--accent);opacity:.25;border-radius:4px}
.fan .iz i{position:absolute;top:-4px;bottom:-4px;width:3px;background:var(--accent);margin-left:-1.5px;border-radius:2px}
.deg{text-align:right;font-variant-numeric:tabular-nums;font-size:14.5px;white-space:nowrap}
@media (max-width:600px){.hbar li,.fan li{grid-template-columns:1fr 84px;gap:4px 10px}
.hbar .iz,.fan .iz{grid-column:1/-1;grid-row:2}.head h1{font-size:25px}:root{--gutter:16px}}
.kpi .v small{font-size:15px;color:var(--muted);font-weight:400;margin-left:4px}
table.t{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
table.t th,table.t td{padding:7px 10px;border-bottom:1px solid var(--border);text-align:right;white-space:nowrap}
table.t th:first-child,table.t td:first-child{text-align:left}table.t th{font-weight:500;color:var(--muted)}
.yigin{display:flex;height:22px;gap:2px}.yigin b{display:block;height:100%}
.yigin b:first-child{border-radius:4px 0 0 4px}.yigin b:last-child{border-radius:0 4px 4px 0}
.legend b{font-weight:500;color:var(--text)}.nw{white-space:nowrap}
.nasil .body h3{font-size:14px;font-weight:600;color:var(--text);margin:18px 0 6px}.nasil .body h3:first-child{margin-top:0}
.nasil .body p{margin:0 0 8px}
"""


# ------------------------------------------------------------------------------------------- sayfa
def _n(x: float) -> str:
    """Binlik ayırıcı nokta: 1327 → '1.327'."""
    return f"{x:,.0f}".replace(",", ".")


def _sa(dk_gun: float, gun: int) -> float:
    return dk_gun * gun / 60


def sayfa(ctx: dict) -> str:
    css = gl.sayfa_css()
    H, K7, K30, n7, n30 = ctx["haftalik"], ctx["k7"], ctx["k30"], ctx["n7"], ctx["n30"]
    Z7, Z30 = ctx.get("z7"), ctx.get("z30")
    yil = {g: _sa(K30[g], 365) for g in K30}
    zyil = {k: _sa(Z30[k], 365) for k in Z30} if Z30 else {}
    bas = (f"Son 30 günün temposuyla 1 yılda {_n(yil['agent'])} saat agent ve terminal, {_n(yil['video'])} saat video"
           )
    bas += (f", agentlarla {_n(zyil['ogrenme'])} saat öğrenme." if zyil else ".")
    Y = ctx["yelpaze"]
    y30 = next((y for y in Y if y["ad"] == "Son 30 gün gibi"), None)
    kpis = [("Agent + terminal", f"{_n(yil['agent'])}<small>sa/yıl</small>",
             f"son 7 gün temposu {_n(_sa(K7['agent'], 365))}"),
            ("Video", f"{_n(yil['video'])}<small>sa/yıl</small>",
             f"son 7 gün temposu {_n(_sa(K7['video'], 365))}")]
    if zyil:
        kpis.append(("Öğrenme + ders", f"{_n(zyil['ogrenme'])}<small>sa/yıl</small>",
                     "agentlarla konuşurken"))
    if y30:
        kpis.append(("30 günde odak", f"{y30['p50']:.0f}<small>sa</small>", f"%80 olasılıkla {y30['p10']:.0f}–{y30['p90']:.0f}"))
    k_html = "".join(f'<div class="kpi"><h3>{e(h)}</h3><div class="v">{v}</div><div class="f">{e(f)}</div></div>'
                     for h, v, f in kpis)
    legend = "".join(f'<li><i style="background:{r}"></i>{e(a)}</li>' for _, a, _, r in GRUPLAR)
    olc = max(yil.values()) or 1
    bars = bar_satirlari([(AD[g], RENK[g], yil[g], _sa(K7[g], 365)) for g, *_ in GRUPLAR], olc, "sa")
    tab = ['<table class="t"><tr><th>Kategori</th>' + "".join(f"<th>{u} gün</th>" for u in UFUK)
           + "".join(f"<th>{u} gün (son 7)</th>" for u in UFUK) + "</tr>"]
    for g, *_ in GRUPLAR:
        tab.append(f"<tr><td>{e(AD[g])}</td>" + "".join(f"<td>{_n(_sa(K30[g], u))}</td>" for u in UFUK)
                   + "".join(f"<td>{_n(_sa(K7[g], u))}</td>" for u in UFUK) + "</tr>")
    zsec = ""
    nasil: list[str] = []          # "Nasıl hesaplandı?" (sayfa sonu, kapalı): yöntem ve geliştirici notları
    if Z30:
        zolc = max(zyil.values()) or 1
        zbars = bar_satirlari([(a, "var(--accent)" if k in ZIHIN_VURGU else "var(--gri-orta)", zyil[k], _sa(Z7[k], 365))
                               for k, a, _ in ZIHIN], zolc, "sa")
        for k, a, _ in ZIHIN:
            tab.append(f"<tr><td>{e(a)} (prompt)</td>" + "".join(f"<td>{_n(_sa(Z30[k], u))}</td>"
                                                                for u in UFUK)
                       + "".join(f"<td>{_n(_sa(Z7[k], u))}</td>" for u in UFUK) + "</tr>")
        zsec = f"""<section class="panel"><h2>Agentlarla konuşurken <span class="meta">bu tempoyla 1 yılda, saat</span></h2>
{zbars}
<p class="note">Agentlara yazarken geçen süre. Son 30 gün: {ctx['zn30']} gün, son 7 gün: {ctx['zn7']} gün veri.
Çizgi: son 7 günün temposu.</p></section>"""
        nasil.append("<h3>Agentlarla konuşurken</h3><p>Prompt dikkat süresi: ardışık iki prompt arası ≤10 dk ise o süre "
                     "sayıldı. Vurgulu çubuklar hedefe hizalı kovalar (öğrenme + ders, üretim, operasyon).</p>")
    tab.append("</table>")
    gun_sec = ""
    if ctx["gunler"]:
        yl = "".join(f'<li><i style="background:{r}"></i>{e(y.title())}</li>' for y, r in YER_RENK.items())
        gun_sec = f"""<section class="panel"><h2>Gün gün <span class="meta">son {len(ctx['gunler'])} gün</span></h2>
<ul class="legend">{yl}<li><i style="background:{YER_YOK_RENK}"></i>Dışarı / belirsiz</li></ul>
<div class="chart">{svg_gunler(ctx['gunler'], 1000, 13, 'genis')}{svg_gunler(ctx['gunler'], 400, 11, 'dar')}</div>
<p class="note">Odak dakikası, renk o günün yeri. Boş sütun: o gün kayıt yok.</p></section>"""
    hz_sec = ""
    if ctx.get("hz30"):
        kov = [k for k, *_ in HEDEF_KOVA]
        h7, h30, hp = ctx["hz7"], ctx["hz30"], ctx["hz_onceki7"]

        def hiz(t):
            return sum(t[k] for k in kov)

        def tum(t):
            return sum(t.values()) or 1.0

        pay7, pay30, payp = hiz(h7) / tum(h7), hiz(h30) / tum(h30), hiz(hp) / tum(hp)
        kpis.insert(0, ("Hedefe hizalı odak", f"{hiz(h7):.0f}<small>dk/gün</small>",
                        f"son 7 gün · odakta pay %{pay7 * 100:.0f}\nson 30 gün: {hiz(h30):.0f} dk/gün"))
        isaret = ""
        if tum(h7) > tum(hp) * 1.05 and pay7 < payp - 0.05:
            isaret = (f'<p class="note"><span class="dot warn"></span> Odak geçen haftaya göre arttı ({tum(hp):.0f} → '
                      f'{tum(h7):.0f} dk/gün) ama hizalı pay düştü (%{payp * 100:.0f} → %{pay7 * 100:.0f}): odak yanlış '
                      f'yere gidiyor olabilir.</p>')
        bilesim = "".join(
            f'<li><i style="background:{r}"></i>{e(a)} <b class="nw">{h30[k]:.0f} dk</b></li>' for k, a, r in HEDEF_KOVA)
        if h30.get("yari", 0) >= 1:
            bilesim += (f'<li><i style="background:{YARI_DOLGU}"></i>{e(YARI[1])} '
                        f'<b class="nw">{h30["yari"]:.0f} dk</b></li>')
        bilesim += (f'<li><i style="background:{HIZASIZ_RENK}"></i>Hedef dışı <b class="nw">{h30["hizasiz"]:.0f} dk</b></li>'
                    + (f'<li><i style="background:{BILINMEZ_RENK};outline:1px solid var(--border-strong)"></i>Prompt kaydı yok '
                       f'<b class="nw">{h30["bilinmez"]:.0f} dk</b></li>' if h30["bilinmez"] >= 1 else ""))
        seg = "".join(f'<b style="width:{100 * h30[k] / tum(h30):.2f}%;background:{r}" title="{e(a)}"></b>'
                      for k, a, r in HEDEF_KOVA + [(YARI[0], YARI[1], YARI_DOLGU), ("hizasiz", "Hedef dışı", HIZASIZ_RENK),
                                                   ("bilinmez", "Prompt kaydı yok", BILINMEZ_RENK)] if h30.get(k, 0) > 0)
        gunler_hz = [d for d in ctx["gunler"]]
        hz_sec = f"""<section class="panel"><h2>Hedefe hizalı odak <span class="meta">son 30 gün, günlük ortalama</span></h2>
<div class="yigin">{seg}</div>
<ul class="legend">{bilesim}</ul>
{isaret}
<div class="chart">{svg_hizali(gunler_hz, 1000, 220, 13, 'genis')}{svg_hizali(gunler_hz, 400, 190, 11, 'dar')}</div>
<p class="note">Bu tempoyla 1 yılda {_n(_sa(hiz(h30), 365))} saat hizalı odak.</p></section>"""
        nasil.append("""<h3>Hedefe hizalı odak</h3><p>Eşleme: Probot/CAD pencereleri doğrudan üretim;
agent ve terminal odağı o günün prompt dikkat payına göre öğrenme, ders, üretim ve operasyona bölünür; operasyon agent köküne
göre ayrılır: Probot üretimi (baskı, stok, teslim) hizalı, sunucu/agent bakımı hedef dışı, ayrılamayan kısım "yarı hizalı" (toplama
katılmaz). Review, bürokrasi, meta ve diğer pencereler hedef dışı. Hedefler: /srv/cfv/hedefler.md (taslak).</p>""")
        for k, a, _ in HEDEF_KOVA:
            tab.insert(-1, f"<tr><td>{e(a)} (hizalı odak)</td>" + "".join(f"<td>{_n(_sa(h30[k], u))}</td>" for u in UFUK)
                       + "".join(f"<td>{_n(_sa(h7[k], u))}</td>" for u in UFUK) + "</tr>")
        k_html = "".join(f'<div class="kpi"><h3>{e(h)}</h3><div class="v">{v}</div><div class="f">'
                         + "<br>".join(f'<span class="nw">{e(x)}</span>' for x in f.split("\n")) + "</div></div>"
                         for h, v, f in kpis)
    hafta_ilk, hafta_son = H[0]["bas"], H[-1]["bas"]
    return f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light"><meta name="robots" content="noindex">
<title>Böyle devam edersen</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='%232a6fdb'/%3E%3C/svg%3E">
<style>{css}{EK_CSS}</style></head><body>
<header class="top"><span class="brand">CFV · Böyle devam edersen</span><span class="meta">güncellendi {e(ctx['guncel'])} ·
<a href="bugun-model-vs-ben.html">Bugün →</a></span></header>
<main><div class="page">
<section class="head">
<h1><span class="dot accent"></span>{e(bas)}</h1>
<p class="lede">PC kaydı son gün {e(gl._gun_ad(ctx['son']))} · son 30 günde {n30}, son 7 günde {n7} gün veri</p>
</section>
<section class="kpis">{k_html}</section>
{hz_sec}
<section class="panel"><h2>Zaman nereye gidiyor <span class="meta">haftalık pay, %</span></h2>
<ul class="legend">{legend}</ul>
<div class="chart">{svg_hafta(H, 1000, 340, 13, 'genis')}{svg_hafta(H, 400, 280, 11, 'dar')}</div>
<p class="note">{len(H)} hafta, {e(gl._gun_ad(hafta_ilk.isoformat()))} – {e(gl._gun_ad(hafta_son.isoformat()))}. Arada görünmeyen
haftalarda laptop kaydı yok{f" ya da çok seyrek ({ctx['h_atilan']} hafta çıkarıldı)" if ctx.get('h_atilan') else ""}.</p>
</section>
<section class="panel"><h2>Bu tempoyla 1 yılda <span class="meta">PC başında, saat</span></h2>
{bars}
<p class="note">Çubuk: son 30 günün temposu. Çizgi: son 7 günün temposu.</p>
</section>
{zsec}
<section class="panel"><h2>Önümüzdeki 30 günde odak <span class="meta">toplam saat, %10–90 aralığı ve ortanca</span></h2>
{yelpaze_html(Y)}
<p class="note">Çizgi en olası toplam, bant %80 olasılıkla düşeceği aralık.</p>
</section>
{gun_sec}
<section class="panel"><details><summary>Tablo: 30 / 90 / 365 gün</summary><div class="body tablo">{''.join(tab)}
<p class="note">Saat. Tempo, son 30 (ya da 7) takvim gününde verisi olan günlerin ortalaması; kayıt olmayan gün sıfır sayılmadı.</p>
</div></details></section>
<section class="panel nasil"><details><summary>Nasıl hesaplandı?</summary><div class="body">
{''.join(nasil)}
<h3>Önümüzdeki 30 gün</h3>
<p>Her senaryo {SIM} kez 30 gün çekildi (bootstrap): geçmiş günlerden rastgele 30 gün seçilip odakları toplandı.
"{e(SENARYO_ODAK)}": dağıtıcıya giden aktif sürenin %5'i odağa geçer varsayımı, yani üst sınır.</p>
{f'<p>{e(ctx["model_not"])}</p>' if ctx.get("model_not") else ""}
<h3>Kategoriler</h3>
<p>Kategoriler cfv.worktrack_analiz'den, ham pencere başlığı sayfada yok.</p>
</div></details></section>
</div></main>
</body></html>
"""


def topla(bugun: dt.date, simdi: dt.datetime) -> dict:
    wt = wa.out_dir()
    K = gunluk_kat(wt / "kategori_gunluk.tsv")
    H, h_atilan = haftalik(wt / "haftalik.tsv", sorted(K))
    K = {d: v for d, v in K.items() if d < bugun.isoformat()}
    son = max(K)
    gruplar = [g for g, *_ in GRUPLAR]
    k7, n7 = tempo(K, son, 7, gruplar)
    k30, n30 = tempo(K, son, 30, gruplar)
    Z = zihin_oku(_p("CFV_ZIHIN", "/srv/cfv/zihin") / "gunluk.tsv")
    Z = {d: v for d, v in Z.items() if d < bugun.isoformat()}
    ctx = {"haftalik": H, "h_atilan": h_atilan, "k7": k7, "k30": k30, "n7": n7, "n30": n30, "son": son,
           "guncel": f"{simdi.day} {gl.AYLAR[simdi.month - 1][:3]} {simdi:%H:%M}"}
    if Z:
        zs = max(Z)
        zk = [k for k, *_ in ZIHIN]
        ctx["z7"], ctx["zn7"] = tempo(Z, zs, 7, zk)
        ctx["z30"], ctx["zn30"] = tempo(Z, zs, 30, zk)
    O = {d: v for d, v in odak_gunleri(wt / "gunluk.tsv").items() if d < bugun.isoformat()}
    zdir = _p("CFV_ZIHIN", "/srv/cfv/zihin")
    zp = zihin_paylari(zdir / "gunluk.tsv", operasyon_bolumu(_p("CFV_ZIHIN_ETIKET", str(zdir / ".ara" / "etiketli.jsonl"))))
    if zp:
        HZ = {d: v for d, v in hizali_odak(wt / "odak_bloklari.tsv", zp).items() if d < bugun.isoformat()}
        ctx["hizali"] = HZ
        kovalar = [k for k, *_ in HEDEF_KOVA] + [YARI[0], "hizasiz", "bilinmez"]
        for n in (7, 30):
            t, c = tempo(HZ, son, n, kovalar)
            ctx[f"hz{n}"], ctx[f"hzn{n}"] = t, c
        # önceki 7 gün (8–14 gün önce): eğilim işareti için
        onceki_son = (dt.date.fromisoformat(son) - dt.timedelta(days=7)).isoformat()
        ctx["hz_onceki7"], _ = tempo(HZ, onceki_son, 7, kovalar)
    model = son_tahmin(_p("CFV_TAHMIN", "/srv/cfv/tahmin") / "donmus")
    ctx["yelpaze"] = yelpaze(O, son, model, seed=int(bugun.strftime("%Y%m%d")))
    ctx["model_not"] = (model or {}).get("not")
    # gün gün (son 42 takvim günü)
    kp = _p("CFV_KONUM", "/srv/cfv/konum") / "gunler.tsv"
    yer = {r["tarih"]: r["karar"] for r in gl._tsv(kp)} if kp.is_file() else {}
    s = dt.date.fromisoformat(son)
    ctx["gunler"] = [{"gun": d, "odak": O[d]["odak"] if d in O else None, "hz": (ctx.get("hizali") or {}).get(d),
                      "yer": yer.get(d)}
                     for d in ((s - dt.timedelta(days=k)).isoformat() for k in range(41, -1, -1))]
    return ctx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cikti", default=os.environ.get("CFV_GIDIS_CIKTI"))
    ap.add_argument("--bugun", default=None)
    a = ap.parse_args(argv)
    simdi = dt.datetime.now(gl.DEFAULT_TZ)
    bugun = dt.date.fromisoformat(a.bugun) if a.bugun else simdi.date()
    text = sayfa(topla(bugun, simdi))
    if a.cikti:
        gl.yaz(Path(a.cikti), text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
