"""Sağlık paneli: kilo, kalori/protein, uyku. YALNIZ cfv-site içinde, giriş arkasında (/saglik) sunulur;
gizli linkli statik sayfalara (gelecek/gidis) sağlık verisi KONMAZ (server-cfv, 2026-12-03).

Kaynaklar (salt okunur, yalnız okunur):
    CFV_SITE_DIET  diet.jsonl  (gerçeği /mnt/depo1/cfv/diet/diet.jsonl, cfv-diet yazar)
    CFV_SITE_UYKU  uyku.tsv    (gerçeği /srv/cfv/uyku/uyku.tsv)
    CFV_SITE_ZIHIN zihin.tsv   (gerçeği /srv/cfv/zihin/gunluk.tsv; YALNIZ tarih, ag_sinir, in_sinir sütunları okunur)
Varsayılan: <CFV_DATA>/processed/saglik/{diet.jsonl,uyku.tsv}; serviste CFV_DATA=mock-data → sentetik.

CFV_SITE_REQUIRE_SYNTHETIC=1 iken dosyanın İÇİNDE sentetik işareti yoksa NotSynthetic (503) — gerçek dosyaya
yol çevrilse bile sunulmaz: diet.jsonl'de {"tip": "meta", "synthetic": true} satırı, uyku.tsv'de ilk satır
"# synthetic=1" (zihin.tsv de aynı). Gerçek veriye geçiş Tuna onayı + şifre ister.

Serbest metin alanları (yiyecek, not, kilo_not, ogun, ag_sinir_sebep, in_sinir_baglam, temalar) hiç okunmaz/basılmaz; yalnız tarih, sayı ve koşul kodu.
Uyku tahmini: sonraki gece için zaman ağırlıklı (yarı ömür 21 gün, gelecek paneliyle aynı) medyan ve p10–p90;
geçmiş 30 gecede geri test (yalnız o geceden önceki veriyle) ve son-7-gece ortalamasıyla kıyas sayfada yazar.
kilo_kosul (cfv-diet): "standart" (kahve+tuvalet sonrası, kıyafetsiz) ana çizgi; "kahve_oncesi" (kıyafetli, tuvalet öncesi) ≈ +1.4 kg okur → çizgide
−1.4 düzeltilmiş, ham değer ayrıca soluk nokta; "bozuk_giyinik" ve "tahmin" çizgiye/KPI'ya girmez, kesik halka.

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
import re
from pathlib import Path

from cfv import db
from cfv.timeutil import DEFAULT_TZ
from cfv_site.data import NotSynthetic

YARI_OMUR = 21.0                                   # gün; tahmin_dondur ile aynı
KAHVE_FARK = 1.4                                   # kahve_oncesi − standart, kg (cfv-main)
KOSULLAR = ("standart", "kahve_oncesi", "bozuk_giyinik", "tahmin", "bilinmiyor")
KOSUL_AD = {"standart": "standart", "kahve_oncesi": "kahve öncesi", "bozuk_giyinik": "giyinik (bozuk)",
            "tahmin": "tahmin", "bilinmiyor": "koşul yok"}
CIZGI_DISI = ("bozuk_giyinik", "tahmin")              # ana çizgiye ve KPI'ya girmez; soluk kesik halka
ARALIKLAR = (30, 90, 365)
GUNLUK_GUN, GUNLUK_GORUNEN = 14, 7                   # gün gün satırları: 7 açık, 7 "önceki" içinde
MINI_GUN = 7                                         # mini zaman çizgisi (öğün + takviye saatleri)
DENGE_OLCEK = 1000.0                                 # denge çubuğu: ±1000 kcal = yarım genişlik
GUN_KISA = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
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


def _saat(v) -> str | None:
    """'8:05' / '08.05' / '08:05' → '08:05'; geçersizse None."""
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(v or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _kisa(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def diet_oku(p: Path, sentetik_sart: bool) -> dict:
    """→ {"kilo": [{tarih, kg, kosul}], "gun": [{tarih, kcal, bakim_kcal, net_kcal, protein_g, adim, aktif_kcal,
    kayit, ogun_n, kafein_mg}], "ogun": [{tarih, saat, kcal, protein_g, karb_g, yag_g, kafein_mg}],
    "takviye": [{tarih, saat, ad, doz, birim}]}. Öğünde yiyecek/ogun/not ve takviyede not OKUNMAZ; takviye adı
    yalnız /saglik'te gösterilir. Günlük satırı olmayan günün kcal/protein'i öğün toplamından gelir."""
    out = {"kilo": [], "gun": [], "ogun": [], "takviye": []}
    if not p.is_file():
        return out
    sentetik, kilo, gun, ogun, takviye = False, {}, {}, [], []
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
        if tip == "ogun":
            ogun.append({"tarih": t, "saat": _saat(r.get("saat")),
                         **{k: _sayi(r.get(k)) for k in ("kcal", "protein_g", "karb_g", "yag_g", "kafein_mg")}})
            continue
        if tip == "takviye":
            ad = _kisa(r.get("ad"), 40)
            if ad:
                takviye.append({"tarih": t, "saat": _saat(r.get("saat")), "ad": ad, "doz": _sayi(r.get("doz")),
                                "birim": _kisa(r.get("birim"), 12)})
            continue
        if tip == "tarti":
            kg, kosul = _sayi(r.get("kg")), r.get("kosul")
        elif tip == "gun":
            kg, kosul = _sayi(r.get("kilo_kg")), r.get("kilo_kosul")
            g = {k: _sayi(r.get(k)) for k in ("kcal", "bakim_kcal", "net_kcal", "protein_g", "adim", "aktif_kcal")}
            if g["net_kcal"] is None and g["kcal"] is not None and g["bakim_kcal"] is not None:
                g["net_kcal"] = g["kcal"] - g["bakim_kcal"]
            k = r.get("kayit") if r.get("kayit") in ("tam", "eksik") else (
                {True: "tam", False: "eksik"}.get(r.get("kayit_tam")) if isinstance(r.get("kayit_tam"), bool) else None)
            if any(v is not None for v in g.values()) or k:
                gun[t] = {"tarih": t, **g, "kayit": k}
        else:
            continue
        if kg is not None and 20 <= kg <= 300:
            kosul = kosul if kosul in KOSULLAR else "bilinmiyor"
            anahtar = (t, round(kg, 1))
            if anahtar not in kilo or tip == "tarti":    # aynı tartım iki yerde: tarti kaydının koşulu esas
                kilo[anahtar] = {"tarih": t, "kg": round(kg, 2), "kosul": kosul}
    if sentetik_sart and not sentetik:
        raise NotSynthetic(str(p))
    og_gun: dict[str, list[dict]] = {}
    for o in ogun:
        og_gun.setdefault(o["tarih"], []).append(o)
    for t, L in og_gun.items():
        g = gun.setdefault(t, {"tarih": t, "kcal": None, "bakim_kcal": None, "net_kcal": None, "protein_g": None,
                               "adim": None, "aktif_kcal": None, "kayit": None})
        for k in ("kcal", "protein_g"):
            if g[k] is None and any(o[k] is not None for o in L):
                g[k] = sum(o[k] or 0 for o in L)
        kaf = [o["kafein_mg"] for o in L if o["kafein_mg"] is not None]
        g["kafein_mg"] = sum(kaf) if kaf else None
    for t, g in gun.items():
        g["ogun_n"] = len(og_gun.get(t, []))
        g.setdefault("kafein_mg", None)
    out["kilo"] = sorted(kilo.values(), key=lambda r: (r["tarih"], r["kg"]))
    out["gun"] = sorted(gun.values(), key=lambda r: r["tarih"])
    out["ogun"] = sorted(ogun, key=lambda r: (r["tarih"], r["saat"] or "99"))
    out["takviye"] = sorted(takviye, key=lambda r: (r["tarih"], r["saat"] or "99"))
    return out


def son_standart(kilo: list[dict], gun: str) -> float | None:
    """O güne kadarki son standart tartı (yoksa son ana-çizgi değeri, kahve öncesi düzeltilmiş)."""
    st = [r for r in kilo if r["tarih"] <= gun and r["kosul"] == "standart"]
    if st:
        return st[-1]["kg"]
    an = [r for r in kilo if r["tarih"] <= gun and ana(r)]
    return duzelt(an[-1]) if an else None


def gunluk(diet: dict, bugun: dt.date, n: int = 14, beden: dict | None = None) -> list[dict]:
    """Son n gün (bugün dahil, yeniden eskiye): kcal, protein, adım (eksikse None — sıfır DEĞİL), kafein, bakım,
    denge (= kcal − bakım; − açık, + fazla), yaklaşık, kayıt ("tam" | "eksik" | "sürüyor" | "yok")."""
    from cfv import beslenme as bs
    G = {r["tarih"]: r for r in diet["gun"]}
    out = []
    for i in range(n):
        d = bugun - dt.timedelta(days=i)
        t = d.isoformat()
        g = G.get(t, {})
        kcal, prot = g.get("kcal"), g.get("protein_g")
        bakim, yaklasik = bs.bakim_kcal(son_standart(diet["kilo"], t), beden, d, g.get("aktif_kcal"), g.get("adim"))
        if bakim is None:
            bakim, yaklasik = g.get("bakim_kcal"), False
        if g.get("kayit"):
            kayit = g["kayit"]
        elif d == bugun:
            kayit = "sürüyor"
        elif not g:
            kayit = "yok"
        else:
            on = g.get("ogun_n", 0)
            kayit = "tam" if kcal is not None and prot is not None and (on >= bs.KAYIT_OGUN_EN_AZ or on == 0) else "eksik"
        out.append({"tarih": t, "kcal": kcal, "protein_g": prot, "adim": g.get("adim"), "kafein_mg": g.get("kafein_mg"),
                    "bakim": bakim, "denge": kcal - bakim if kcal is not None and bakim is not None else None,
                    "yaklasik": yaklasik, "kayit": kayit})
    return out


def _tsv(p: Path, sentetik_sart: bool) -> tuple[list[str], list[list[str]]]:
    if not p.is_file():
        return [], []
    satirlar = p.read_text(encoding="utf-8").splitlines()
    sentetik = bool(satirlar) and satirlar[0].replace(" ", "") == "#synthetic=1"
    if sentetik_sart and not sentetik:
        raise NotSynthetic(str(p))
    satirlar = [s for s in satirlar if not s.startswith("#")]
    if not satirlar:
        return [], []
    return satirlar[0].split("\t"), [s.split("\t") for s in satirlar[1:]]


def ruh_oku(p: Path, sentetik_sart: bool) -> list[dict]:
    """→ [{tarih, ag, in}] sinir skorları 0–10 (agentlara / insanlara). Yalnız bu üç sütun okunur."""
    bas, rs = _tsv(p, sentetik_sart)
    if "tarih" not in bas:
        return []
    it = bas.index("tarih")
    ia, ii = (bas.index(k) if k in bas else None for k in ("ag_sinir", "in_sinir"))
    out = []
    for c in rs:
        t = _tarih(c[it]) if len(c) > it else None
        if not t:
            continue
        a, i = (_sayi(c[j]) if j is not None and len(c) > j and c[j] != "" else None for j in (ia, ii))
        a, i = (v if v is not None and 0 <= v <= 10 else None for v in (a, i))
        if a is not None or i is not None:
            out.append({"tarih": t, "ag": a, "in": i})
    return sorted(out, key=lambda r: r["tarih"])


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


def ana(r: dict) -> bool:
    """Ana çizgi ve KPI: standart + düzeltilmiş kahve öncesi (+ koşulu yazılmamış eski kayıt)."""
    return r["kosul"] not in CIZGI_DISI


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


def _agirlikli_yuzdelik(degerler: list[float], agirlik: list[float], qs=(0.1, 0.5, 0.9)) -> list[float]:
    """Ağırlıklı yüzdelik (kümülatif ağırlığın orta noktasında doğrusal ara değer)."""
    ikili = sorted(zip(degerler, agirlik))
    top = sum(w for _, w in ikili)
    noktalar, kum = [], 0.0
    for v, w in ikili:
        noktalar.append(((kum + w / 2) / top, v))
        kum += w
    out = []
    for q in qs:
        if q <= noktalar[0][0]:
            out.append(noktalar[0][1])
        elif q >= noktalar[-1][0]:
            out.append(noktalar[-1][1])
        else:
            for (p0, v0), (p1, v1) in zip(noktalar, noktalar[1:]):
                if p0 <= q <= p1:
                    out.append(v0 + (v1 - v0) * (q - p0) / (p1 - p0) if p1 > p0 else v0)
                    break
    return out


def _tahmin_gece(gecmis: list[dict], hedef: dt.date, pencere: int = 120):
    """hedef geceden ÖNCEKİ son `pencere` gün → (süre p10/p50/p90, yatış dk p10/p50/p90 [18:00 tabanlı], n)."""
    rs = [r for r in gecmis if hedef - dt.timedelta(days=pencere) <= dt.date.fromisoformat(r["gece"]) < hedef]
    if len(rs) < 7:
        return None
    w = [0.5 ** ((hedef - dt.date.fromisoformat(r["gece"])).days / YARI_OMUR) for r in rs]
    sure = _agirlikli_yuzdelik([r["sure_sa"] for r in rs], w)
    yat = [((_saat_dk(r["uyuma"]) or 0) - 18 * 60) % 1440 for r in rs]
    return sure, _agirlikli_yuzdelik(yat, w), len(rs)


def _dk_saat(dk_18: float) -> str:
    m = round(dk_18 + 18 * 60) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def uyku_tahmini(uyku: list[dict], bugun: dt.date) -> dict | None:
    """Sonraki gece için tahmin + geçmiş 30 gecede geri test (ağırlıklı medyan vs son 7 gece ortalaması, MAE sa)."""
    if not uyku:
        return None
    hedef = dt.date.fromisoformat(uyku[-1]["gece"]) + dt.timedelta(days=1)
    if hedef < bugun - dt.timedelta(days=2):          # veri bayat: tahmin gösterme
        return None
    t = _tahmin_gece(uyku, hedef)
    if not t:
        return None
    (s10, s50, s90), (y10, y50, y90), n = t
    hata_m, hata_7 = [], []
    for r in uyku[-30:]:
        g = dt.date.fromisoformat(r["gece"])
        tt = _tahmin_gece(uyku, g)
        once = [x["sure_sa"] for x in uyku if dt.date.fromisoformat(x["gece"]) < g][-7:]
        if tt and len(once) == 7:
            hata_m.append(abs(tt[0][1] - r["sure_sa"]))
            hata_7.append(abs(sum(once) / 7 - r["sure_sa"]))
    return {"gece": hedef.isoformat(), "sure": (s10, s50, s90), "yatis": tuple(map(_dk_saat, (y10, y50, y90))),
            "n": n, "mae": _ort(hata_m), "mae_son7": _ort(hata_7), "n_test": len(hata_m)}


def topla(bugun: dt.date | None = None, gun: int = 90, sentetik_sart: bool | None = None) -> dict:
    bugun = bugun or dt.datetime.now(DEFAULT_TZ).date()
    if sentetik_sart is None:
        sentetik_sart = os.environ.get("CFV_SITE_REQUIRE_SYNTHETIC") == "1"
    gun = gun if gun in ARALIKLAR else 90
    d0 = (bugun - dt.timedelta(days=gun)).isoformat()
    diet = diet_oku(kaynak("CFV_SITE_DIET", "diet.jsonl"), sentetik_sart)
    uyku = uyku_oku(kaynak("CFV_SITE_UYKU", "uyku.tsv"), sentetik_sart)
    ruh = ruh_oku(kaynak("CFV_SITE_ZIHIN", "zihin.tsv"), sentetik_sart)
    kilo = [r for r in diet["kilo"] if r["tarih"] >= d0]
    kal = [r for r in diet["gun"] if r["tarih"] >= d0]
    uy = [r for r in uyku if r["gece"] >= d0]
    rh = [r for r in ruh if r["tarih"] >= d0]
    d7, d30 = ((bugun - dt.timedelta(days=k)).isoformat() for k in (7, 30))

    kpi = {}
    gercek = [r for r in diet["kilo"] if ana(r)]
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
    r7 = [r for r in ruh if r["tarih"] >= d7]
    if r7:
        kpi["sinir"] = {"ag": _ort(r["ag"] for r in r7), "in": _ort(r["in"] for r in r7), "n": len(r7)}
    tahmin = uyku_tahmini(uyku, bugun)
    from cfv import beslenme as bs
    gunler = gunluk(diet, bugun, GUNLUK_GUN, bs.beden_oku(sentetik_sart=sentetik_sart))
    m0 = (bugun - dt.timedelta(days=MINI_GUN - 1)).isoformat()
    mini = {"ogun": [r for r in diet["ogun"] if r["tarih"] >= m0],
            "takviye": [r for r in diet["takviye"] if r["tarih"] >= m0]}
    ilk = [r[0]["tarih"] for r in (kilo, kal, rh) if r] + ([uy[0]["gece"]] if uy else [])
    eksen0 = max(dt.date.fromisoformat(d0), dt.date.fromisoformat(min(ilk)) - dt.timedelta(days=1)) if ilk \
        else dt.date.fromisoformat(d0)                  # boş sol alan olmasın; grafikler ortak başlangıçla hizalı
    d1 = max(bugun, dt.date.fromisoformat(tahmin["gece"])) if tahmin else bugun
    return {"bugun": bugun, "gun": gun, "d0": eksen0, "d1": d1, "kilo": kilo, "kalori": kal,
            "uyku": uy, "ruh": rh, "tahmin": tahmin, "kpi": kpi, "sentetik": sentetik_sart,
            "gunluk": gunler, "mini": mini}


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


H, SOL, SAG, UST, ALT = 220, 44, 14, 10, 24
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
    e = Eksen(ctx["d0"], ctx["d1"], lo - pay, hi + pay, w)
    ic = [_izgara(e, _adimlar(e.y0, e.y1), lambda v: _ond(v, 0 if v == int(v) else 1))]
    cizgi = [(e.x(r["tarih"]), e.y(duzelt(r))) for r in rs if ana(r)]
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
        elif r["kosul"] in CIZGI_DISI:
            ic.append(f'<circle class="nokta-disi" cx="{x:.1f}" cy="{yd:.1f}" r="4">'
                      f'<title>{_e(ad)}: {_ond(r["kg"])} kg (çizgiye girmez)</title></circle>')
        else:
            sinif = "nokta-duz" if r["kosul"] == "standart" else "nokta-bos"
            ic.append(f'<circle class="{sinif}" cx="{x:.1f}" cy="{yd:.1f}" r="4.5">'
                      f'<title>{_e(ad)}: {_ond(r["kg"])} kg</title></circle>')
    return _svg("".join(ic), "Kilo, düzeltilmiş", w)


def svg_cubuklar(ctx: dict, satirlar: list[dict], anahtar: str, tarih: str, ref: float | None,
                 bicim, baslik, etiket: str, ust_min: float = 0, ref_ad: str = "", w: int = GENIS) -> str:
    rs = [r for r in satirlar if r.get(anahtar) is not None]
    if not rs:
        return ""
    ust = max([ust_min] + [r[anahtar] for r in rs] + [r.get("bakim_kcal") or 0 for r in rs if anahtar == "kcal"])
    e = Eksen(ctx["d0"], ctx["d1"], 0, ust * 1.08, w)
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
    t = ctx.get("tahmin") if anahtar == "sure_sa" else None
    if t:                                           # sonraki gece: p10–p90 bıyık + medyan halkası
        x = e.x(t["gece"])
        y10, y50, y90 = (e.y(v) for v in t["sure"])
        bas = (f'{_gun_ad(t["gece"])} gecesi tahmini: {_ond(t["sure"][1])} sa '
               f'(%80 aralık {_ond(t["sure"][0])}–{_ond(t["sure"][2])}), yatış ~{t["yatis"][1]}')
        ic.append(f'<g class="tahmin"><title>{_e(bas)}</title>'
                  f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y90:.1f}" y2="{y10:.1f}"/>'
                  f'<line x1="{x - 4:.1f}" x2="{x + 4:.1f}" y1="{y90:.1f}" y2="{y90:.1f}"/>'
                  f'<line x1="{x - 4:.1f}" x2="{x + 4:.1f}" y1="{y10:.1f}" y2="{y10:.1f}"/>'
                  f'<circle cx="{x:.1f}" cy="{y50:.1f}" r="4.5"/></g>')
    if ref is not None:
        y = e.y(ref)
        ic.append(f'<line class="ref" x1="{SOL}" x2="{w - SAG}" y1="{y:.1f}" y2="{y:.1f}"><title>{_e(ref_ad)}</title></line>')
    return _svg("".join(ic), etiket, w)


def svg_sinir(ctx: dict, w: int = GENIS) -> str:
    rs = ctx["ruh"]
    if not rs:
        return ""
    e = Eksen(ctx["d0"], ctx["d1"], 0, 10, w)
    ic = [_izgara(e, [0, 2.5, 5, 7.5, 10], lambda v: _ond(v, 0 if v == int(v) else 1))]
    for k, sinif, ad in (("in", "sinir-in", "insanlara"), ("ag", "sinir-ag", "agentlara")):
        pts = [(e.x(r["tarih"]), e.y(r[k]), r) for r in rs if r[k] is not None]
        if len(pts) > 1:
            ic.append(f'<polyline class="{sinif}-cizgi" points="'
                      + " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts) + '"/>')
        for x, y, r in pts:
            ic.append(f'<circle class="{sinif}" cx="{x:.1f}" cy="{y:.1f}" r="3.5">'
                      f'<title>{_gun_ad(r["tarih"])} · {ad}: {_ond(r[k])}/10</title></circle>')
    return _svg("".join(ic), "Sinir skoru, 0–10", w)


def _kpi(deger: str, birim: str, ad: str, alt: str = "") -> str:
    return (f'<div class="kpi"><div class="kpi-ad">{_e(ad)}</div><div class="kpi-deger">{deger}'
            f'<small>{_e(birim)}</small></div>{f"<div class=kpi-alt>{alt}</div>" if alt else ""}</div>')


def _denge_metin(r: dict) -> str:
    d = r["denge"]
    if d is None:
        return '<span class="g-yok">—</span>' if r["kcal"] is not None else ""
    yon = "açık" if d < 0 else "fazla" if d > 0 else "denge"
    return ("≈" if r["yaklasik"] else "") + f"{_isaret(d, 0)} {yon}"


def _denge_cubuk(d: float | None, w: int = 140) -> str:
    """Ortası 0; açık sola (accent), fazla sağa (--saglik). ±DENGE_OLCEK yarım genişlik."""
    m = w / 2
    ic = f'<line class="g-sifir" x1="{m}" y1="0" x2="{m}" y2="10"/>'
    if d is not None:
        L = min(m, abs(d) / DENGE_OLCEK * m)
        x = m - L if d < 0 else m
        ic += f'<rect class="{"g-acik" if d < 0 else "g-fazla"}" x="{x:.1f}" y="2" width="{max(L, 1):.1f}" height="6" rx="1"/>'
    return f'<svg class="g-cubuk" viewBox="0 0 {w} 10" width="{w}" height="10" aria-hidden="true">{ic}</svg>'


KAYIT_AD = {"tam": "kayıt tam", "eksik": "kayıt eksik", "sürüyor": "gün sürüyor", "yok": "kayıt yok"}


def gun_satiri(r: dict) -> str:
    d = dt.date.fromisoformat(r["tarih"])
    sayi = lambda v, b="": f"{_ond(v, 0)}{b}" if v is not None else '<span class="g-yok">—</span>'  # noqa: E731
    k = r["kayit"]
    return (f'<div class="g-satir"><span class="g-gun">{GUN_KISA[d.weekday()]} {d.day}</span>'
            f'<span>{sayi(r["kcal"])}</span><span>{sayi(r["protein_g"], " g")}</span><span>{sayi(r["adim"])}</span>'
            f'<span class="g-denge">{_denge_cubuk(r["denge"])}<b>{_denge_metin(r)}</b></span>'
            f'<span class="g-kayit {k}" title="{KAYIT_AD[k]}" aria-label="{KAYIT_AD[k]}"></span></div>')


def gunluk_bolum(ctx: dict) -> str:
    G = ctx.get("gunluk") or []
    if not any(r["kcal"] is not None or r["adim"] is not None for r in G):
        return ""
    bas = ('<div class="g-satir g-bas"><span></span><span>kcal</span><span>protein</span><span>adım</span>'
           '<span>denge</span><span></span></div>')
    acik = "".join(gun_satiri(r) for r in G[:GUNLUK_GORUNEN])
    once = "".join(gun_satiri(r) for r in G[GUNLUK_GORUNEN:])
    return ('<section class="gunluk"><h2>Gün gün</h2>'
            + _gosterge(("i-acik", "açık"), ("i-fazla", "fazla"), ("i-tam", "kayıt tam"), ("i-eksik", "eksik"))
            + bas + acik + (f'<details><summary>Önceki {len(G) - GUNLUK_GORUNEN} gün</summary>{once}</details>' if once else "")
            + "</section>")


MINI_SOL, MINI_SATIR, MINI_UST = 46, 24, 18


def svg_mini(ctx: dict, w: int = GENIS) -> str:
    """Son MINI_GUN gün × 24 saat: öğün daire (alan ~ kcal), takviye eşkenar dörtgen. Saatsiz kayıt sağ kenarda."""
    M = ctx.get("mini") or {}
    if not any(r["saat"] for r in M.get("ogun", []) + M.get("takviye", [])):
        return ""  # saatli kayıt yoksa çizelge boş kalır; yalnız takviye satırı gösterilir
    bugun = ctx["bugun"]
    gunler = [(bugun - dt.timedelta(days=i)).isoformat() for i in range(MINI_GUN)]
    sag = 18
    gw = w - MINI_SOL - sag
    X = lambda saat: MINI_SOL + (int(saat[:2]) * 60 + int(saat[3:])) / 1440 * gw if saat else w - sag / 2  # noqa: E731
    h = MINI_UST + MINI_SATIR * len(gunler) + 4
    ic = []
    for sa in (0, 6, 12, 18, 24):
        x = MINI_SOL + sa / 24 * gw
        ic.append(f'<line class="izgara" x1="{x:.1f}" y1="{MINI_UST - 4}" x2="{x:.1f}" y2="{h - 4}"/>'
                  f'<text class="eksen" x="{x:.1f}" y="11" text-anchor="middle">{sa:02d}</text>')
    for i, t in enumerate(gunler):
        y = MINI_UST + MINI_SATIR * i + MINI_SATIR / 2
        d = dt.date.fromisoformat(t)
        ic.append(f'<text class="eksen" x="0" y="{y + 4:.1f}">{GUN_KISA[d.weekday()]} {d.day}</text>')
        for o in (r for r in M.get("ogun", []) if r["tarih"] == t and (r["saat"] or r["kcal"])):
            rr = 3 + min(6.0, math.sqrt(o["kcal"] or 0) / 5)
            bas = " · ".join(p for p in (o["saat"] or "saat yok", f'{_ond(o["kcal"], 0)} kcal' if o["kcal"] is not None else "",
                                          f'{_ond(o["protein_g"], 0)} g protein' if o["protein_g"] is not None else "",
                                          f'{_ond(o["kafein_mg"], 0)} mg kafein' if o["kafein_mg"] else "") if p)
            ic.append(f'<circle class="m-ogun{"" if o["saat"] else " saatsiz"}" cx="{X(o["saat"]):.1f}" cy="{y:.1f}" '
                      f'r="{rr:.1f}"><title>{_e(bas)}</title></circle>')
        for k in (r for r in M.get("takviye", []) if r["tarih"] == t):
            x = X(k["saat"])
            doz = f' {_ond(k["doz"], 0 if k["doz"] == int(k["doz"]) else 1)} {k["birim"]}'.rstrip() if k["doz"] is not None else ""
            ic.append(f'<rect class="m-takviye{"" if k["saat"] else " saatsiz"}" x="{x - 4:.1f}" y="{y - 4:.1f}" '
                      f'width="8" height="8" transform="rotate(45 {x:.1f} {y:.1f})">'
                      f'<title>{_e((k["saat"] or "saat yok") + " · " + k["ad"] + doz)}</title></rect>')
    return (f'<svg class="grafik mini {"genis" if w == GENIS else "dar"}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="Son {MINI_GUN} gün öğün ve takviye saatleri">{"".join(ic)}</svg>')


def mini_bolum(ctx: dict) -> str:
    sv = iki(svg_mini, ctx)
    say: dict[str, int] = {}
    for k in ctx["mini"]["takviye"]:
        say[k["ad"]] = say.get(k["ad"], 0) + 1
    liste = " · ".join(f"{_e(a)} {n}" for a, n in sorted(say.items(), key=lambda x: (-x[1], x[0])))
    if not sv and not liste:
        return ""
    return ('<section class="mini-bolum"><h2>Saatler</h2>'
            + (_gosterge(("i-ogun", "öğün"), ("i-takviye", "takviye")) + sv if sv else "")
            + (f'<p class="not">Takviye, {MINI_GUN} gün: {liste}</p>' if liste else "") + "</section>")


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
    bolum = [b for b in (gunluk_bolum(ctx), mini_bolum(ctx)) if b]
    kilo = iki(svg_kilo, ctx)
    if kilo:
        satir = "".join(
            f'<tr><td>{_gun_ad(r["tarih"])}</td><td>{KOSUL_AD[r["kosul"]]}</td><td>{_ond(r["kg"])}</td>'
            f'<td>{_ond(duzelt(r)) if ana(r) else "çizgi dışı"}</td></tr>' for r in reversed(ctx["kilo"]))
        bolum.append(
            '<section><h2>Kilo</h2>'
            + _gosterge(("i-duz", f"standart · kahve öncesi −{_ond(KAHVE_FARK)}"),
                        ("i-kahve-ham", "kahve öncesi, ham"), ("i-disi", "giyinik / tahmin")) + kilo
            + f'<details><summary>Ölçümler</summary><p class="not">Çizgi standart tartım (kahve ve tuvalet sonrası, '
              f'kıyafetsiz). Kahve öncesi tartımlar (kıyafetli, tuvalet öncesi) −{_ond(KAHVE_FARK)} kg düzeltilir; '
              f'giyinik ve tahmin çizgiye girmez.</p><table><thead><tr><th>Gün</th><th>Koşul</th><th>Ham kg</th>'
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
        t, tnot = ctx["tahmin"], ""
        if t:
            tnot = (f'<p class="not"><b>{_gun_ad(t["gece"])} gecesi ≈ {_ond(t["sure"][1])} sa</b> '
                    f'({_ond(t["sure"][0])}–{_ond(t["sure"][2])}) · yatış ~{t["yatis"][1]}</p>')
            if t["n_test"]:
                tnot += (f'<details><summary>Tahmin hatası</summary><p class="not">Son {t["n"]} gece, yakın geceler ağır '
                         f'basar. Geçmiş {t["n_test"]} gecede ortalama hata {_ond(t["mae"])} sa; son 7 gece ortalaması '
                         f'{_ond(t["mae_son7"])} sa.</p></details>')
        bolum.append('<section><h2>Uyku</h2>' + tnot
                     + _gosterge(("i-cubuk", "süre, sa"), ("i-soluk", "düşük güven"), ("i-ref", "7 sa"))
                     + (_gosterge(("i-tahmin-uyku", "tahmin, %80 aralık")) if t else "") + uy + "</section>")
    sn = iki(svg_sinir, ctx)
    if sn:
        ks = ctx["kpi"].get("sinir", {})
        ozet = " · ".join(p for p in (
            f"agentlara {_ond(ks['ag'])}" if ks.get("ag") is not None else "",
            f"insanlara {_ond(ks['in'])}" if ks.get("in") is not None else "") if p)
        bolum.append('<section><h2>Sinir skoru</h2>'
                     + (f'<p class="not">Son {ks["n"]} gün: {ozet} (0–10)</p>' if ozet else "")
                     + _gosterge(("i-duz", "agentlara"), ("i-kahve", "insanlara")) + sn + "</section>")
    if not bolum:
        bolum.append('<section><p class="not">Bu aralıkta sağlık verisi yok.</p></section>')
    etiket = '<span class="tag">örnek veri</span>' if ctx["sentetik"] else ""
    return f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>CFV sağlık</title><link rel="stylesheet" href="/static/saglik.css"></head><body>
<header class="ust"><a class="marka" href="/">CFV</a><span class="bas">Sağlık</span>{etiket}
<nav class="aralik" aria-label="Aralık">{araliklar}</nav></header>
<main><div class="kpis">{"".join(kpis)}</div>{"".join(bolum)}
</main></body></html>"""


# ------------------------------------------------------------------ sentetik örnek veri
def sentetik_uret(dizin: Path, seed: int = 7, bugun: dt.date | None = None, gun: int = 120) -> None:
    """Gerçek veriyle ilgisi olmayan, rastgele örnek diet.jsonl + uyku.tsv + zihin.tsv (içlerinde sentetik işareti)."""
    rng = random.Random(seed)
    r2 = random.Random(seed * 7919 + 1)        # öğün/takviye ayrı akış: eski kilo/uyku dizisi değişmesin
    bugun = bugun or dt.datetime.now(DEFAULT_TZ).date()
    dizin.mkdir(parents=True, exist_ok=True)
    diet = [{"tip": "meta", "synthetic": True, "uretici": "cfv_site.saglik@1"}]
    kg = 80.0
    uyku = ["# synthetic=1", "gece\tuyuma\tuyanma\tsüre_sa\tson_sinyal_türü\tilk_sinyal_türü\tgüven"]
    for i in range(gun, 0, -1):
        d = bugun - dt.timedelta(days=i)
        kg += rng.gauss(-0.02, 0.15)
        if rng.random() < 0.18:
            kosul = rng.choices(["kahve_oncesi", "standart", "tahmin", "bozuk_giyinik"], [5, 3, 1, 0.4])[0]
            olcum = kg + {"kahve_oncesi": KAHVE_FARK, "bozuk_giyinik": 1.0}.get(kosul, 0) + rng.gauss(0, 0.2)
            diet.append({"tip": "tarti", "tarih": d.isoformat(), "kg": round(olcum, 1), "kosul": kosul, "not": ""})
        if i <= 45 and rng.random() < 0.8:
            bakim = round(2300 + rng.gauss(0, 120))
            kcal = round(max(900, rng.gauss(2000, 350)))
            prot, adim = round(max(40, rng.gauss(110, 25))), round(max(1000, rng.gauss(7000, 2500)))
            diet.append({"tip": "gun", "tarih": d.isoformat(), "kcal": kcal, "bakim_kcal": bakim,
                         "net_kcal": kcal - bakim, "protein_g": prot,
                         "adim": adim if r2.random() < 0.6 else None,          # Zepp kapalı: adım çoğu gün yok
                         "kilo_kg": None, "kilo_kosul": None, "not": "", "kilo_not": ""})
            diet += _sentetik_ogunler(r2, d, kcal, prot, tam=r2.random() < 0.8)
        if i <= 45:
            diet += _sentetik_takviye(r2, d)
        if rng.random() < 0.92:
            yat = dt.datetime.combine(d, dt.time(23)) + dt.timedelta(minutes=rng.gauss(90, 50))
            sure = max(3.5, rng.gauss(7.0, 1.0))
            kalk = yat + dt.timedelta(hours=sure)
            uyku.append(f"{d.isoformat()}\t{yat:%Y-%m-%dT%H:%M}\t{kalk:%Y-%m-%dT%H:%M}\t{sure:.2f}\twa\twa\t"
                        + rng.choices(["orta", "düşük", "yüksek"], [6, 3, 1])[0])
    zihin = ["# synthetic=1", "tarih\ttemalar\tag_sinir\tag_sinir_sebep\tin_sinir\tin_sinir_baglam"]
    for i in range(gun, 0, -1):
        d = bugun - dt.timedelta(days=i)
        if rng.random() < 0.85:
            ag = min(10.0, max(0.0, rng.gauss(2.5, 1.6)))
            ins = "" if rng.random() < 0.3 else f"{min(10.0, max(0.0, rng.gauss(1.0, 1.0))):.1f}"
            zihin.append(f"{d.isoformat()}\t\t{ag:.1f}\t\t{ins}\t")
    (dizin / "zihin.tsv").write_text("\n".join(zihin) + "\n", encoding="utf-8")
    (dizin / "diet.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in diet), encoding="utf-8")
    (dizin / "uyku.tsv").write_text("\n".join(uyku) + "\n", encoding="utf-8")
    (dizin / "beden.json").write_text(json.dumps({"synthetic": True, "boy_cm": 178, "dogum_yili": 2000,
                                                  "cinsiyet": "e"}) + "\n", encoding="utf-8")


SENTETIK_TAKVIYE = (("Takviye A", 5, "g", "08:30", 0.75), ("Takviye B", 200, "mg", "22:30", 0.4),
                    ("Takviye C", 1000, "IU", None, 0.2))


def _sentetik_ogunler(rng: random.Random, d: dt.date, kcal: float, prot: float, tam: bool) -> list[dict]:
    """Günün kcal/protein'ini 3–4 öğüne böler (eksik günde 2); saat, karb, yağ, kafein uydurma."""
    saatler = ["08:10", "13:00", "16:30", "20:00"][: (rng.choice([3, 4]) if tam else 2)]
    pay = [rng.uniform(0.6, 1.4) for _ in saatler]
    out = []
    for saat, p in zip(saatler, pay):
        k = kcal * p / sum(pay)
        sa = dt.datetime.strptime(saat, "%H:%M") + dt.timedelta(minutes=rng.randint(-40, 40))
        out.append({"tip": "ogun", "tarih": d.isoformat(), "saat": f"{sa:%H:%M}", "ogun": "", "yiyecek": "",
                    "kcal": round(k), "protein_g": round(prot * p / sum(pay)), "karb_g": round(k * 0.45 / 4),
                    "yag_g": round(k * 0.3 / 9), "kafein_mg": rng.choice([0, 0, 80, 120]) if saat < "17" else 0,
                    "not": ""})
    return out


def _sentetik_takviye(rng: random.Random, d: dt.date) -> list[dict]:
    out = []
    for ad, doz, birim, saat, p in SENTETIK_TAKVIYE:
        if rng.random() < p:
            s = (dt.datetime.strptime(saat, "%H:%M") + dt.timedelta(minutes=rng.randint(-50, 50))).strftime("%H:%M") \
                if saat else None
            out.append({"tip": "takviye", "tarih": d.isoformat(), "saat": s, "ad": ad, "doz": doz, "birim": birim,
                        "not": ""})
    return out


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
