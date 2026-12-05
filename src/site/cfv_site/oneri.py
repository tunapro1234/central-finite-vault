"""Bugün'ün tek önerisi (PLAN §4.1 öneri motoru). Saf fonksiyonlar; ilk uyan kural kazanır.

Faz 1'de yalnız 4, 5 ve 8 açık (1–3, 6–7 plan/elle blok deposu ister → Faz 2). Butonlar Faz 2'ye kadar
yerel çalışır (tarayıcıda zamanlayıcı/hatırlatma); sunucuya bir şey yazılmaz.

Girdi saatleri ondalık saat (14.5 = 14:30). Etkinlikler: {"a": 13.0, "b": 14.0, "ad": "Toplantı"}.
Metinde ham takvim başlığı yok; etkinlik adı çağıran tarafta sınıf adına (Toplantı/Mola/Etkinlik) indirgenir.
"""

from __future__ import annotations

from cfv_site import bicim

PENCERE_MIN = 60 / 60        # boş pencere en az 60 dk
GUN_SONU = 24.0
SIRADAKI_ESIK = 60 / 60      # kural 5: sonraki etkinlik 60 dk içinde


def bos_pencereler(t: float, etkinlikler: list[dict], son: float = GUN_SONU, en_cok: int = 3,
                   en_kisa: float = PENCERE_MIN, kapali: list[tuple[float, float]] | None = None) -> list[dict]:
    """Şimdiden gün sonuna takvim boşlukları (≥ en_kisa saat). kapali: yol/okul/uyku gibi hariç aralıklar.
    Başlangıç bir sonraki çeyrek saate yuvarlanır."""
    a0 = -(-t * 4 // 1) / 4          # yukarı çeyrek
    dolu = sorted([(e["a"], e["b"]) for e in etkinlikler if e["b"] > a0] + list(kapali or []))
    out, imlec = [], a0
    for a, b in dolu:
        if a - imlec >= en_kisa - 1e-9:
            out.append({"a": imlec, "b": a})
        imlec = max(imlec, b)
    if son - imlec >= en_kisa - 1e-9:
        out.append({"a": imlec, "b": son})
    for p in out:
        p["dk"] = int(round((p["b"] - p["a"]) * 60))
    return out[:en_cok]


KURAL4_EN_AZ = 8          # son 20 dk'nın en az bu kadarı dağınık değilse "dağınık" denmez


def kural4(dagitici: dict | None, suren: int | None = None) -> dict | None:
    """Odak uyarısının dağılma/zapping ölçüsü açık: son 20 dk'nın kaçı dağınık. Şu an süren bir iş serisi
    varsa (aynı sınıflandırma: kareler ile süren blok tek kaynaktan) dağınık önerisi çıkmaz."""
    if not dagitici or not dagitici.get("acik") or suren:
        return None
    n = int(dagitici.get("daginik", 0))
    if n < KURAL4_EN_AZ:
        return None
    return {"kural": 4, "cumle": f"Son 20 dk'nın {n}'{_iyelik(n)} dağınık",
            "dakikalar": dagitici.get("dakikalar"),
            "butonlar": [{"ad": "25 dk blok başlat", "eylem": "blok", "dk": 25, "birincil": True},
                         {"ad": "Bu iş sayılır", "eylem": "sayilir"}]}


def _iyelik(n: int) -> str:
    """14'ü · 6'sı · 20'si · 9'u (3. tekil iyelik)"""
    from cfv_site.bicim import _okunus_sonu
    w = _okunus_sonu(n)
    u = next(c for c in reversed(w) if c in "aeıioöuü")
    v = {"a": "ı", "ı": "ı", "e": "i", "i": "i", "o": "u", "u": "u", "ö": "ü", "ü": "ü"}[u]
    return ("s" if w[-1] in "aeıioöuü" else "") + v


def kural5(t: float, etkinlikler: list[dict]) -> dict | None:
    """Sonraki takvim bloğu 60 dk içinde."""
    sonraki = sorted((e for e in etkinlikler if e["a"] > t), key=lambda e: e["a"])
    if not sonraki or sonraki[0]["a"] - t > SIRADAKI_ESIK + 1e-9:
        return None
    e = sonraki[0]
    kalan = int(round((e["a"] - t) * 60))
    return {"kural": 5, "cumle": f"Sıradaki: {bicim.saat(e['a'])} {e['ad']} · {bicim.sure(kalan)} sonra",
            "butonlar": [{"ad": "Şimdi başla", "eylem": "blok", "dk": min(25, kalan), "birincil": True}]}


def kural8(t: float, etkinlikler: list[dict], kapali: list[tuple[float, float]] | None = None) -> dict:
    """Hiçbiri: sıradaki boş pencere. Pencere yoksa (gün doldu) sakin bir kapanış cümlesi."""
    p = bos_pencereler(t, etkinlikler, kapali=kapali, en_cok=1)
    if not p:
        return {"kural": 8, "cumle": "Bugün için boş pencere kalmadı", "butonlar": []}
    w = p[0]
    simdi = w["a"] - t < 0.25 + 1e-9
    cumle = (f"Şimdi {bicim.sure(w['dk'])} boş pencere var" if simdi
             else f"Sıradaki boş pencere {bicim.saat(w['a'])}–{bicim.saat(w['b'])}")
    return {"kural": 8, "cumle": cumle, "pencere": w,
            "butonlar": [{"ad": "25 dk blok başlat" if simdi else "Pencereyi al",
                          "eylem": "blok" if simdi else "pencere", "dk": 25, "birincil": True}]}


def sec(t: float, etkinlikler: list[dict], dagitici: dict | None = None,
        kapali: list[tuple[float, float]] | None = None, suren: int | None = None) -> dict:
    """İlk uyan kural: 4 → 5 → 8."""
    return kural4(dagitici, suren) or kural5(t, etkinlikler) or kural8(t, etkinlikler, kapali)
