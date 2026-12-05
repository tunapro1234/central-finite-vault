"""Türkçe biçim (PLAN §5). static/bicim.js aynı fonksiyonları içerir; ikisi tests/fixtures/bicim-ornek.json ile denetlenir.

Sayı ile birim arasında NBSP (U+00A0); eksi işareti U+2212. Dakika girdileri float olabilir, yuvarlanır.
"""

from __future__ import annotations

import datetime as dt

NB = " "
EKSI = "−"
GUN = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
AY = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")


def sure(dk: float | None) -> str:
    """54 dk · 1 sa 12 dk · 2 sa · None → —"""
    if dk is None:
        return "—"
    n = max(0, int(round(dk)))
    sa, d = divmod(n, 60)
    if not sa:
        return f"{d}{NB}dk"
    if not d:
        return f"{sa}{NB}sa"
    return f"{sa}{NB}sa {d}{NB}dk"


def fark(dk: float | None) -> str:
    """+15 dk · −1 sa 1 dk · |x| < 5 → aynı"""
    if dk is None:
        return "—"
    if abs(dk) < 5:
        return "aynı"
    return ("+" if dk > 0 else EKSI) + sure(abs(dk))


def yuvarla5(dk: float) -> int:
    return int(5 * round(dk / 5))


def tahmin(dk: float | None) -> str:
    """≈ 4 sa 5 dk (5 dk'ya yuvarlanır)"""
    if dk is None:
        return "—"
    return f"≈{NB}{sure(yuvarla5(dk))}"


def aralik(lo: float | None, hi: float | None) -> str:
    """2 sa 20 – 2 sa 55 dk; aynı birimde ilk birim düşmez (okunurluk), 5 dk'ya yuvarlanır."""
    if lo is None or hi is None:
        return "—"
    a, b = yuvarla5(lo), yuvarla5(hi)
    if a == b:
        return sure(a)
    return f"{sure(a)} – {sure(b)}"


def saat(t: float | dt.datetime | dt.time | None) -> str:
    """24 saat: 14.5 → 14:30; datetime/time da olur."""
    if t is None:
        return "—"
    if isinstance(t, (dt.datetime, dt.time)):
        return f"{t.hour:02d}:{t.minute:02d}"
    n = int(round(t * 60))
    n = min(n, 24 * 60)
    return f"{n // 60:02d}:{n % 60:02d}"


def tarih(g: dt.date | str) -> str:
    """Cmt 5 Ara"""
    if isinstance(g, str):
        g = dt.date.fromisoformat(g)
    return f"{GUN[g.weekday()]} {g.day} {AY[g.month - 1]}"


def yuzde(x: float | None) -> str:
    """0.09 → %9 (oran girdisi)"""
    if x is None:
        return "—"
    return f"%{int(round(x * 100))}"


def sayi(n: float | None) -> str:
    """1851 → 1.851"""
    if n is None:
        return "—"
    s = f"{int(round(abs(n))):,}".replace(",", ".")
    return (EKSI if n < 0 else "") + s


# yönelme hâli eki (-a/-e/-ya/-ye) — sayının okunuşunun son ünlüsüne göre
_SON = {0: "sıfır", 1: "bir", 2: "iki", 3: "üç", 4: "dört", 5: "beş", 6: "altı", 7: "yedi", 8: "sekiz", 9: "dokuz"}
_ONLAR = {10: "on", 20: "yirmi", 30: "otuz", 40: "kırk", 50: "elli", 60: "altmış", 70: "yetmiş", 80: "seksen",
          90: "doksan"}


def _okunus_sonu(n: int) -> str:
    n = abs(n)
    if n == 0:
        return "sıfır"
    if n % 10:
        return _SON[n % 10]
    if n % 100:
        return _ONLAR[n % 100]
    if n % 1000:
        return "yüz"
    if n % 1_000_000:
        return "bin"
    return "milyon"


def ek(n: int) -> str:
    """40'a · 50'ye · 3'e · 6'ya · 100'e"""
    w = _okunus_sonu(int(n))
    son_unlu = next(c for c in reversed(w) if c in "aeıioöuü")
    kalin = son_unlu in "aıou"
    unlu_son = w[-1] in "aeıioöuü"
    return f"{int(n)}'{'y' if unlu_son else ''}{'a' if kalin else 'e'}"


def saat_den(t) -> str:
    """10:30'dan · 11:40'tan · 09:00'dan · 14:05'ten (saatin okunuşuna göre ayrılma eki)"""
    s = saat(t)
    hh, mm = (int(x) for x in s.split(":"))
    w = _okunus_sonu(mm if mm else hh)
    son_unlu = next(c for c in reversed(w) if c in "aeıioöuü")
    return f"{s}'{'t' if w[-1] in 'fstkçşhp' else 'd'}{'a' if son_unlu in 'aıou' else 'e'}n"


def kesinlik(p: float) -> str:
    """0.85 → büyük ihtimalle (100'de 85)"""
    k = int(round(p * 100))
    if k >= 80:
        s = "büyük ihtimalle"
    elif k >= 60:
        s = "muhtemelen"
    elif k >= 40:
        s = "belki"
    else:
        s = "pek olası değil"
    return f"{s} (100'de {k})"
