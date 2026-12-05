"""Gün ritmi (PLAN §4.2–4.3, Faz 2): sabah tahmini, akşam kapanışı, Model vs Ben 20 noktası. Saf fonksiyonlar.

Yalnız sayı ve saat; metinde pencere başlığı, takvim başlığı ya da sağlık değeri yok.
"""

from __future__ import annotations

import datetime as dt
from statistics import NormalDist

from cfv_site import bicim

TAHMIN_SON_SAAT = 11.0      # tahmin 11:00'e kadar …
TAHMIN_SON_ODAK = 60        # … ya da ilk 60 dk odak gelene kadar
OGLE = (11.5, 15.0)
Z90 = NormalDist().inv_cdf(0.9)


# ------------------------------------------------------------------------------------------- sabah
def tahmin_acik(t: float, odak: int | None, tahmin: dict | None, gecildi: bool, bugun: bool,
                oyun: str = "her_gun", pazartesi: bool = True) -> bool:
    """oyun (Ayarlar): her_gun · pazartesi (yalnız Pazartesi) · kapali."""
    if oyun == "kapali" or (oyun == "pazartesi" and not pazartesi):
        return False
    return bool(bugun and t < TAHMIN_SON_SAAT and (odak or 0) < TAHMIN_SON_ODAK and tahmin is None and not gecildi)


# ------------------------------------------------------------------------------------------- 20 nokta
def yirmi_nokta(lo: float, hi: float) -> list[float]:
    """Modelin 20 olası günü: P10 = lo, P90 = hi kabul edilen normal dağılımın 20 eşit-olasılık noktası."""
    if hi <= lo:
        return [float(lo)] * 20
    mu, sigma = (lo + hi) / 2, (hi - lo) / (2 * Z90)
    return [max(0.0, mu + sigma * NormalDist().inv_cdf((i + 0.5) / 20)) for i in range(20)]


def gecer(simdi_tahmin: float, noktalar: list[float]) -> int:
    return sum(1 for v in noktalar if simdi_tahmin > v)


# ------------------------------------------------------------------------------------------- akşam kapanışı
def _bosluklar(bloklar: list[dict], bas: float, son: float, etk: list[dict]) -> list[tuple[float, float]]:
    """Bloklar arası boşluklar (takvim etkinliği düşülmüş), yalnız [bas, son] içinde."""
    dolu = sorted([(b["a"], b["b"]) for b in bloklar] + [(e["a"], e["b"]) for e in etk])
    out, imlec = [], bas
    for a, b in dolu:
        if b <= imlec:
            continue
        if a > imlec:
            out.append((imlec, min(a, son)))
        imlec = max(imlec, b)
    return [(a, b) for a, b in out if b > a]


def kapanis(bloklar: list[dict], t: float, etk: list[dict], ogle: tuple[float, float] = OGLE) -> dict:
    """{"iyi": {...}|None, "kacan": {...}|None}. İyi: en uzun blok. Kaçan: ilk ve son blok arasındaki en uzun boşluk
    (öğle penceresindeyse "Öğle arası")."""
    if not bloklar:
        return {"iyi": None, "kacan": None}
    en = max(bloklar, key=lambda b: (b["b"] - b["a"], -b["a"]))
    iyi = {"dk": int(round((en["b"] - en["a"]) * 60)), "a": en["a"],
           "metin": f"En uzun blok {bicim.sure(int(round((en['b'] - en['a']) * 60)))} ({bicim.saat(en['a'])})"}
    ilk, son = min(b["a"] for b in bloklar), max(b["b"] for b in bloklar)
    bos = _bosluklar(bloklar, ilk, min(son, t), etk)
    kacan = None
    if bos:
        a, b = max(bos, key=lambda x: x[1] - x[0])
        dk = int(round((b - a) * 60))
        if dk >= 30:
            ogle_mu = a < ogle[1] and b > ogle[0] and (min(b, ogle[1]) - max(a, ogle[0])) * 60 >= dk / 2
            ad = "Öğle arası" if ogle_mu else "En uzun ara"
            kacan = {"dk": dk, "a": a, "b": b, "ogle": ogle_mu,
                     "metin": f"{ad} {bicim.sure(dk)} ({bicim.saat(a)}–{bicim.saat(b)})"}
    return {"iyi": iyi, "kacan": kacan}


def yarina(pencereler_yarin: list[dict], kacan: dict | None) -> dict | None:
    """Yarına tek değişiklik (kural tabanlı; bulgu tabanlı öneri Faz 4). Önce yarının ilk penceresi."""
    if not pencereler_yarin:
        return None
    p = pencereler_yarin[0]
    if kacan and kacan.get("ogle") and kacan["dk"] > 50:
        metin = f"Yarın öğle arası 40 dk · ilk pencere {bicim.saat(p['a'])}–{bicim.saat(p['b'])}"
    else:
        metin = f"Yarın ilk pencere {bicim.saat(p['a'])}–{bicim.saat(p['b'])}"
    return {"metin": metin, "a": p["a"], "b": p["b"]}


def skor_hafta(satirlar: list[tuple[str, float | None, float | None, float | None]]) -> tuple[int, int]:
    """[(gün, sen, model, gerçek)] → (model puanı, sen puanı). Gerçeğe yakın olan alır; eşitlik/eksik veri sayılmaz."""
    m = s = 0
    for _, sen, model, gercek in satirlar:
        if sen is None or model is None or gercek is None:
            continue
        ds, dm = abs(sen - gercek), abs(model - gercek)
        if ds < dm:
            s += 1
        elif dm < ds:
            m += 1
    return m, s


def benzer_gunler(gun: dt.date, gecmis: list[dict], odak: float | None, tip: str, n: int = 3) -> list[dict]:
    """Kapanmış gün: aynı tipte, gün sonu odağı en yakın n gün (bugünden önce)."""
    if odak is None:
        return []
    ayni = [p for p in gecmis if p["gun"] != gun.isoformat() and p["tip"] == tip and p["gun"] < gun.isoformat()] or \
        [p for p in gecmis if p["gun"] < gun.isoformat()]
    yakin = sorted(ayni, key=lambda p: (abs(p["odak"] - odak), p["gun"]))[:n]
    return [{"g": p["gun"], "odak": int(round(p["odak"])), "tarih": bicim.tarih(dt.date.fromisoformat(p["gun"]))}
            for p in sorted(yakin, key=lambda p: p["gun"], reverse=True)]
