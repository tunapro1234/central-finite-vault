"""Odak penceresi önerisi (PLAN §4.1, saf fonksiyon). gelecek.odak_bloklari geçmişi verir; öneriyi bu modül üretir.

Formül: takvim boşluğu ≥ 60 dk ∩ son 8 haftada aynı gün tipinde odaklı geçen saatler ∩ okul/yol saatleri hariç.
En çok 3 pencere döner; her pencere en çok 2 sa.
"""

from __future__ import annotations

import datetime as dt
import math

EN_KISA = 1.0           # sa
EN_UZUN = 2.0           # sa
ODAKLI_PAY = 0.30       # o saatte ≥ 15 dk odak olan günlerin payı
ODAKLI_DK = 15
OKUL_KAPALI = (8.0, 17.5)     # okul günü: okul + yol (ders listesi yok; kaba sınır)
GUN_SONU = 24.0
GUN_BAS = 8.0           # 08:00'den önce pencere önerilmez (yarın planı 06:00'dan aranır)


def saat_payi(gecmis: list[dict], gun: dt.date, tip: str, hafta: int = 8) -> list[float]:
    """24 saatin her biri için: aynı gün tipindeki son `hafta` haftanın kaçında o saatte ≥ 15 dk odak var (0–1)."""
    sinir = (gun - dt.timedelta(weeks=hafta)).isoformat()
    ayni = [p for p in gecmis if p.get("tip") == tip and sinir <= p["gun"] < gun.isoformat()]
    if len(ayni) < 3:
        ayni = [p for p in gecmis if sinir <= p["gun"] < gun.isoformat()]
    if not ayni:
        return [0.0] * 24
    pay = []
    for h in range(24):
        n = sum(1 for p in ayni if p["egri"][h + 1] - p["egri"][h] >= ODAKLI_DK)
        pay.append(n / len(ayni))
    return pay


def _bosluklar(bas: float, etkinlikler: list[dict], kapali: list[tuple[float, float]]) -> list[tuple[float, float]]:
    dolu = sorted([(e["a"], e["b"]) for e in etkinlikler] + list(kapali))
    out, imlec = [], bas
    for a, b in dolu:
        if b <= imlec:
            continue
        if a > imlec:
            out.append((imlec, min(a, GUN_SONU)))
        imlec = max(imlec, b)
    if imlec < GUN_SONU:
        out.append((imlec, GUN_SONU))
    return [(a, b) for a, b in out if b - a >= EN_KISA - 1e-9]


def oner(t: float, etkinlikler: list[dict], pay: list[float] | None = None, tip: str = "ev hafta içi",
         en_cok: int = 3, kapali: list[tuple[float, float]] | None = None) -> list[dict]:
    """[{a, b, dk, skor}] — saat sırasına göre. pay yoksa (geçmiş yok) yalnız takvim boşluğu."""
    bas = math.ceil(t * 4 - 1e-9) / 4
    kap = list(kapali or []) + [(0.0, GUN_BAS)]
    if tip == "okul günü":
        kap.append(OKUL_KAPALI)
    adaylar = []
    for a, b in _bosluklar(bas, etkinlikler, kap):
        if pay is None or not any(pay):
            adaylar.append((a, min(b, a + EN_UZUN), 0.0))
            continue
        # boşluk içinde odaklı saatlerin (pay ≥ eşik) kesintisiz parçaları
        h = a
        while h < b - 1e-9:
            hs = int(h)
            if pay[min(hs, 23)] >= ODAKLI_PAY:
                s = h
                while h < b - 1e-9 and pay[min(int(h), 23)] >= ODAKLI_PAY:
                    h = min(b, int(h) + 1.0)
                if h - s >= EN_KISA - 1e-9:
                    e = min(h, s + EN_UZUN)
                    skor = sum(pay[int(x)] for x in range(int(s), int(math.ceil(e)))) / max(1, math.ceil(e) - int(s))
                    adaylar.append((s, e, round(skor, 2)))
            else:
                h = min(b, hs + 1.0)
    if pay is not None and any(pay) and not adaylar:          # odaklı saat kalmadıysa düz boşluğa dön
        return oner(t, etkinlikler, None, tip, en_cok, kapali)
    secim = sorted(adaylar, key=lambda x: (-x[2], x[0]))[:en_cok]
    return [{"a": a, "b": b, "dk": int(round((b - a) * 60)), "skor": s} for a, b, s in sorted(secim)]
