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
