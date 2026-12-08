"""Beslenme ortak hesapları (sağlık verisi: yalnız /saglik, hakem md'si ve gölge model okur).

Bakım kalorisi (cfv-main, 8 Ara): son standart tartıyla Mifflin–St Jeor BMR × 1,2 + aktif kcal;
aktif kcal yoksa adım × 0,04. Adım da yoksa yalnız BMR × 1,2 ve sonuç "yaklaşık" işaretlenir.

Formül repoda; KİŞİSEL DEĞER REPODA YOK. Boy / doğum / cinsiyet yalnız sunucudaki ayar dosyasında durur:
    CFV_BEDEN (varsayılan <CFV_DATA>/config/beden.json):
    {"boy_cm": 175, "dogum": "YYYY-AA-GG" | "dogum_yili": YYYY, "cinsiyet": "e" | "k"}
Dosya yoksa ya da eksikse formül hesaplanmaz (None), çağıran cfv-diet'in yazdığı bakım değerine düşer.
CFV_SITE_REQUIRE_SYNTHETIC=1 iken dosyada "synthetic": true yoksa dosya YOK sayılır.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
from pathlib import Path

PAL_TABAN = 1.2                 # hareketsiz katsayı
ADIM_KCAL = 0.04                # aktif kcal yokken adım başına
KAYIT_OGUN_EN_AZ = 3            # günün kaydı "tam" sayılması için en az öğün satırı (cfv-diet açık işaret yazmadıysa)


def _sayi(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


class SentetikDegil(Exception):
    """CFV_SITE_REQUIRE_SYNTHETIC=1 iken dosyada sentetik işareti yok (site bunu NotSynthetic'e çevirir)."""


KOSULLAR = ("standart", "kahve_oncesi", "bozuk_giyinik", "tahmin", "bilinmiyor")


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


def diet_oku(p: Path, sentetik_sart: bool | None = None) -> dict:
    """→ {"kilo": [{tarih, kg, kosul}], "gun": [{tarih, kcal, bakim_kcal, net_kcal, protein_g, adim, aktif_kcal,
    kayit, ogun_n, kafein_mg}], "ogun": [{tarih, saat, kcal, protein_g, karb_g, yag_g, kafein_mg}],
    "takviye": [{tarih, saat, ad, doz, birim, kaynak}]}. kaynak "eski" (gün düzeyinde geriye dönük kayıt) → saat None. Öğünde yiyecek/ogun/not ve takviyede not OKUNMAZ; takviye adı
    yalnız /saglik'te gösterilir. Günlük satırı olmayan günün kcal/protein'i öğün toplamından gelir."""
    out = {"kilo": [], "gun": [], "ogun": [], "takviye": [], "sentetik": False}
    if sentetik_sart is None:
        sentetik_sart = os.environ.get("CFV_SITE_REQUIRE_SYNTHETIC") == "1"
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
                kaynak = r.get("kaynak") if r.get("kaynak") in ("wa", "eski") else None
                takviye.append({"tarih": t, "saat": None if kaynak == "eski" else _saat(r.get("saat")), "ad": ad,
                                "doz": _sayi(r.get("doz")), "birim": _kisa(r.get("birim"), 12), "kaynak": kaynak})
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
    out["sentetik"] = sentetik
    if sentetik_sart and not sentetik:
        raise SentetikDegil(str(p))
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


def beden_yolu() -> Path:
    from cfv import db
    return Path(os.environ.get("CFV_BEDEN") or db.data_dir() / "config" / "beden.json")


def beden_oku(p: Path | None = None, sentetik_sart: bool | None = None) -> dict | None:
    """→ {"boy_cm", "dogum" (date), "cinsiyet"} ya da None. Değerler hiçbir yere yazılmaz/basılmaz."""
    p = p or beden_yolu()
    if sentetik_sart is None:
        sentetik_sart = os.environ.get("CFV_SITE_REQUIRE_SYNTHETIC") == "1"
    try:
        B = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(B, dict) or (sentetik_sart and B.get("synthetic") is not True):
        return None
    boy, cins = _sayi(B.get("boy_cm")), B.get("cinsiyet")
    try:
        dogum = (dt.date.fromisoformat(str(B["dogum"])) if B.get("dogum")
                 else dt.date(int(B["dogum_yili"]), 7, 1) if B.get("dogum_yili") else None)
    except (ValueError, TypeError):
        dogum = None
    if not boy or not 120 <= boy <= 230 or cins not in ("e", "k") or not dogum:
        return None
    return {"boy_cm": boy, "dogum": dogum, "cinsiyet": cins}


def mifflin_bmr(kg: float, boy_cm: float, yas: float, cinsiyet: str) -> float:
    return 10 * kg + 6.25 * boy_cm - 5 * yas + (5 if cinsiyet == "e" else -161)


def bakim_kcal(kg: float | None, beden: dict | None, gun: dt.date, aktif_kcal: float | None = None,
               adim: float | None = None) -> tuple[float | None, bool]:
    """→ (bakım kcal, yaklaşık_mı). kg = o güne kadarki son standart tartı. Hareket bilgisi yoksa yaklaşık=True."""
    if kg is None or not beden:
        return None, False
    yas = (gun - beden["dogum"]).days / 365.25
    taban = mifflin_bmr(kg, beden["boy_cm"], yas, beden["cinsiyet"]) * PAL_TABAN
    if aktif_kcal is not None:
        return taban + aktif_kcal, False
    if adim is not None:
        return taban + adim * ADIM_KCAL, False
    return taban, True


# ------------------------------------------------------------------ gün özeti (site satırı + gölge model ortak)
KAHVE_FARK = 1.4                 # kahve_oncesi − standart, kg (cfv-main); saglik.KAHVE_FARK ile aynı
CIZGI_DISI = ("bozuk_giyinik", "tahmin")


def son_standart(kilo: list[dict], gun: str) -> float | None:
    """O güne kadarki son standart tartı (yoksa son ana-çizgi değeri, kahve öncesi düzeltilmiş)."""
    st = [r for r in kilo if r["tarih"] <= gun and r["kosul"] == "standart"]
    if st:
        return st[-1]["kg"]
    an = [r for r in kilo if r["tarih"] <= gun and r["kosul"] not in CIZGI_DISI]
    if not an:
        return None
    return an[-1]["kg"] - KAHVE_FARK if an[-1]["kosul"] == "kahve_oncesi" else an[-1]["kg"]


def gun_bakim(diet: dict, g: dict, d: dt.date, beden: dict | None) -> tuple[float | None, bool]:
    """Formül önce (beden.json + son standart tartı); yoksa cfv-diet'in yazdığı bakim_kcal."""
    bakim, yaklasik = bakim_kcal(son_standart(diet["kilo"], d.isoformat()), beden, d, g.get("aktif_kcal"), g.get("adim"))
    if bakim is None:
        return g.get("bakim_kcal"), False
    return bakim, yaklasik


def kayit_durumu(g: dict | None) -> str | None:
    """Bitmiş bir günün kaydı: cfv-diet açık yazdıysa o; yoksa kcal + protein var ve (≥3 öğün ya da öğünsüz günlük satır)
    → "tam", aksi "eksik"; hiç kayıt yoksa None."""
    if not g:
        return None
    if g.get("kayit"):
        return g["kayit"]
    on = g.get("ogun_n", 0)
    return "tam" if g.get("kcal") is not None and g.get("protein_g") is not None and (
        on >= KAYIT_OGUN_EN_AZ or on == 0) else "eksik"


def takviye_anahtar(ad: str) -> str:
    """Takviye adı → özellik soneki (ascii, küçük harf, alt çizgi)."""
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = re.sub(r"[^a-z0-9]+", "_", ad.translate(tr).lower()).strip("_")
    return s[:24] or "x"


def gunluk_ozellik(diet: dict, beden: dict | None) -> tuple[dict[str, dict], list[str]]:
    """Gün → {kcal, denge, protein, adim, kafein_mg, kayit, takviye_<anahtar>: adet}. Kayıt olmayan değer None (sıfır değil).
    Takviye adetleri yalnız ilk takviye kaydından sonraki günler için 0/n (öncesi bilinmiyor → None).
    → (gün sözlüğü, takviye anahtarları)."""
    tk_ilk = min((k["tarih"] for k in diet["takviye"]), default=None)
    anahtar = sorted({takviye_anahtar(k["ad"]) for k in diet["takviye"]})
    tk: dict[str, dict[str, int]] = {}
    for k in diet["takviye"]:
        a = takviye_anahtar(k["ad"])
        tk.setdefault(k["tarih"], {}).setdefault(a, 0)
        tk[k["tarih"]][a] += 1
    G = {g["tarih"]: g for g in diet["gun"]}
    gunler = set(G) | set(tk)
    son = max(gunler, default=None)
    if tk_ilk:                     # takviye kaydı başladıktan sonra kaydı olmayan gün de 0 adet
        d = dt.date.fromisoformat(tk_ilk)
        while d.isoformat() <= son:
            gunler.add(d.isoformat())
            d += dt.timedelta(days=1)
    out = {}
    for t in sorted(gunler):
        g = G.get(t, {})
        d = dt.date.fromisoformat(t)
        kcal = g.get("kcal")
        bakim, _ = gun_bakim(diet, g, d, beden) if g else (None, False)
        r = {"kcal": kcal, "denge": kcal - bakim if kcal is not None and bakim is not None else None,
             "protein": g.get("protein_g"), "adim": g.get("adim"), "kafein_mg": g.get("kafein_mg"),
             "kayit": kayit_durumu(g)}
        for a in anahtar:
            r[f"takviye_{a}"] = tk.get(t, {}).get(a, 0) if tk_ilk and t >= tk_ilk else None
        out[t] = r
    return out, anahtar
