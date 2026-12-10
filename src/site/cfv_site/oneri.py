"""Bugün'ün tek önerisi (PLAN §4.1 öneri motoru). Saf fonksiyonlar; ilk uyan kural kazanır.

Sıra: 1 elle blok → 2 öğle molası → 0 laptop verisi eski → 3 plan kaçıyor → 4 dağınık → 5 sıradaki →
6 plan yok → 7 normalin üstünde → 8 boş pencere. Butonların eylemleri /api/eylem ile kayit.py'ye yazılır.

Girdi saatleri ondalık saat (14.5 = 14:30). Etkinlikler: {"a": 13.0, "b": 14.0, "ad": "Toplantı"}.
Metinde ham takvim başlığı yok; etkinlik adı çağıran tarafta sınıf adına (Toplantı/Mola/Etkinlik) indirgenir.
"""

from __future__ import annotations

from cfv_site import bicim

PENCERE_MIN = 60 / 60        # boş pencere en az 60 dk
GUN_SONU = 24.0
SIRADAKI_ESIK = 60 / 60      # kural 5: sonraki etkinlik/plan bloğu 60 dk içinde
KURAL4_EN_AZ = 8             # son 20 dk'nın en az bu kadarı dağınık değilse "dağınık" denmez
MOLA_PENCERE = (11.5, 15.0)  # kural 2: öğle penceresi
MOLA_BOSTA_DK = 20           # PC en az bu kadar boşta
MOLA_HEDEF = 40              # dk; 40'ta amber, bildirim 45'te
PLAN_GECIKME_DK = 15         # kural 3: plan bloğu başladıktan 15 dk sonra, son 15 dk'da o iş yoksa
KURAL7_ESIK = 10             # dk: "normalin üstünde" demek için en az bu kadar fark
# plan kategorisi → o işi sayan PC kategorileri (Diğer: hepsi sayılır → kural 3 tetiklenmez)
PLAN_KAT_PC = {
    "Ders": {"belge", "video", "video-ders", "ai", "ders"},
    "Üretim": {"gelistirme", "agent", "terminal", "cad-3d", "ai"},
    "Operasyon": {"iletisim", "planlama", "toplanti", "dosya-gorsel", "sistem", "kayit-uzak"},
    "Öğrenme": {"belge", "video", "video-ders", "ai", "web-diger", "arama"},
}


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


def _iyelik(n: int) -> str:
    """14'ü · 6'sı · 20'si · 9'u (3. tekil iyelik)"""
    from cfv_site.bicim import _okunus_sonu
    w = _okunus_sonu(n)
    u = next(c for c in reversed(w) if c in "aeıioöuü")
    v = {"a": "ı", "ı": "ı", "e": "i", "i": "i", "o": "u", "u": "u", "ö": "ü", "ü": "ü"}[u]
    return ("s" if w[-1] in "aeıioöuü" else "") + v


def _b(ad: str, eylem: str, birincil: bool = False, **ek) -> dict:
    return {"ad": ad, "eylem": eylem, "birincil": birincil, **ek}


# ------------------------------------------------------------------------------------------- kurallar
def kural1(elle_blok: dict | None) -> dict | None:
    """Elle blok açık: {"ad": "Ders", "gecen": 32, "dk": 25}."""
    if not elle_blok:
        return None
    g = int(elle_blok["gecen"])
    hedef = int(elle_blok.get("dk") or 0)
    ek = f" · hedef {bicim.sure(hedef)}" if hedef and g < hedef else ""
    su = bicim.sure(max(g, 1))
    dir_ = "'tir" if su.endswith("sa") else "'dır"           # 32 dk'dır · 2 sa'tir (dakikadır / saattir)
    return {"kural": 1, "cumle": f"{elle_blok['ad']} bloğu {su}{dir_} sürüyor{ek}",
            "butonlar": [_b("Bitti", "blok_bitti", True)]}


def kural2(t: float, tip: str, yer: str | None, etkinlikler: list[dict], bosta_dk: float | None,
           uzat: int = 0, dondu: bool = False, pencere: tuple[float, float] = MOLA_PENCERE,
           hedef_dk: int = MOLA_HEDEF) -> dict | None:
    """Öğle molası: 11:30–15:00, ev günü (okul günü değil), yer = ev, şu an takvimde etkinlik yok, PC ≥ 20 dk boşta."""
    if dondu or bosta_dk is None or bosta_dk < MOLA_BOSTA_DK:
        return None
    if not (pencere[0] <= t <= pencere[1]) or tip == "okul günü" or (yer or "ev") != "ev":
        return None
    if any(e["a"] <= t < e["b"] for e in etkinlikler):
        return None
    dk = int(bosta_dk)
    hedef = int(hedef_dk) + int(uzat)
    return {"kural": 2, "cumle": f"Öğle molası {bicim.sure(dk)} · hedef {bicim.sure(hedef)}", "mola": dk,
            "hedef": hedef, "amber": dk >= hedef,
            "butonlar": [_b("Döndüm", "mola_don", True), _b("10 dk daha", "mola_uzat", dk=10)]}


def kural0(son_veri: float | None) -> dict:
    return {"kural": 0, "cumle": f"Son veri {bicim.saat(son_veri)} · laptop kapalı olabilir",
            "butonlar": [_b("Elle blok başlat", "blok_bas", True, dk=25)]}


def plan_simdi(t: float, plan: list[dict] | None, atla: set | None = None) -> dict | None:
    for p in plan or []:
        if p["a"] <= t < p["b"] and p["id"] not in (atla or set()):
            return p
    return None


def kural3(t: float, plan: list[dict] | None, kat_dakikalar: list[str | None] | None,
           basladim: set | None = None, atla: set | None = None, gecikme: int = PLAN_GECIKME_DK) -> dict | None:
    """Plan bloğu içindeyiz, başlayalı ≥ gecikme dk ve son gecikme dakikada o işin hiçbir dakikası yok (Ayarlar)."""
    p = plan_simdi(t, plan, atla)
    if not p or p["id"] in (basladim or set()) or p["kat"] not in PLAN_KAT_PC:
        return None
    gecen = int(round((t - p["a"]) * 60))
    if gecen < gecikme or kat_dakikalar is None:
        return None
    son = [k for k in kat_dakikalar[-gecikme:]]
    if any(k in PLAN_KAT_PC[p["kat"]] for k in son if k):
        return None
    return {"kural": 3, "cumle": f"Plan: {bicim.saat(p['a'])} {p['kat']} · {bicim.sure(gecen)} geçti", "plan_id": p["id"],
            "butonlar": [_b("Başladım", "plan_basladim", True, id=p["id"]), _b("30 dk kaydır", "plan_kaydir", id=p["id"]),
                         _b("Bugün atla", "plan_atla", id=p["id"])]}


def kural4(dagitici: dict | None, suren: int | None = None, esik: int = KURAL4_EN_AZ) -> dict | None:
    """Odak uyarısının dağılma/zapping ölçüsü açık: son 20 dk'nın kaçı dağınık. Şu an süren bir iş serisi
    varsa (aynı sınıflandırma: kareler ile süren blok tek kaynaktan) dağınık önerisi çıkmaz."""
    if not dagitici or not dagitici.get("acik") or suren:
        return None
    n = int(dagitici.get("daginik", 0))
    if n < esik:
        return None
    return {"kural": 4, "cumle": f"Son 20 dk'nın {n}'{_iyelik(n)} dağınık",
            "dakikalar": dagitici.get("dakikalar"),
            "butonlar": [_b("25 dk blok başlat", "blok_bas", True, dk=25), _b("Bu iş sayılır", "sayilir")]}


def kural5(t: float, etkinlikler: list[dict], plan: list[dict] | None = None, atla: set | None = None) -> dict | None:
    """Sonraki plan/takvim bloğu 60 dk içinde."""
    adaylar = [dict(e) for e in etkinlikler if e["a"] > t]
    adaylar += [{"a": p["a"], "b": p["b"], "ad": p["kat"]} for p in plan or [] if p["a"] > t and p["id"] not in (atla or set())]
    sonraki = sorted(adaylar, key=lambda e: e["a"])
    if not sonraki or sonraki[0]["a"] - t > SIRADAKI_ESIK + 1e-9:
        return None
    e = sonraki[0]
    kalan = int(round((e["a"] - t) * 60))
    return {"kural": 5, "cumle": f"Sıradaki: {bicim.saat(e['a'])} {e['ad']} · {bicim.sure(kalan)} sonra",
            "butonlar": [_b("Şimdi başla", "blok_bas", True, dk=max(5, min(25, kalan)))]}


def _saatler(pencereler: list[dict]) -> str:
    return ", ".join(bicim.saat(p["a"]) for p in pencereler)


def kural6(plan: list[dict] | None, pencereler: list[dict], sabah: bool = False) -> dict | None:
    """Bugün için plan yok: modelin pencereleri tek dokunuşla plana yazılır."""
    if plan is not None or not pencereler:
        return None
    n = len(pencereler)
    if sabah:
        cumle = f"{n} pencere: " + " · ".join(bicim.saat(p["a"]) for p in pencereler)
        return {"kural": 6, "cumle": cumle, "pencereler": pencereler,
                "butonlar": [_b("Planı al", "pencereleri_al", True), _b("Düzenle", "plan_duzenle")]}
    return {"kural": 6, "cumle": f"Plan yok · {n} pencere: {_saatler(pencereler)}", "pencereler": pencereler,
            "butonlar": [_b("Pencereleri al", "pencereleri_al", True)]}


def kural7(durum: str, fark: int | None, plan_bloku: dict | None, pencereler: list[dict]) -> dict | None:
    """Normalin üstünde, şu an plan bloğu yok."""
    if durum != "ustunde" or plan_bloku or not fark or fark < KURAL7_ESIK:
        return None
    ek, pen = "", None
    if pencereler:
        pen = pencereler[0]
        ek = f" · sonraki boş pencere {bicim.saat(pen['a'])}"
    return {"kural": 7, "cumle": f"Normalin {bicim.sure(fark)} üstündesin{ek}", "pencere": pen,
            "butonlar": [_b("Pencereyi al", "pencere_al", True, a=pen["a"], b=pen["b"])] if pen else []}


def kural8(t: float, etkinlikler: list[dict], kapali: list[tuple[float, float]] | None = None,
           pencereler: list[dict] | None = None) -> dict:
    """Hiçbiri: sıradaki boş pencere. Pencere yoksa (gün doldu) sakin bir kapanış cümlesi."""
    p = pencereler[:1] if pencereler is not None else bos_pencereler(t, etkinlikler, kapali=kapali, en_cok=1)
    if not p:
        return {"kural": 8, "cumle": "Bugün için boş pencere kalmadı", "butonlar": []}
    w = p[0]
    simdi = w["a"] - t < 0.25 + 1e-9
    cumle = (f"Şimdi {bicim.sure(w['dk'])} boş pencere var" if simdi
             else f"Sıradaki boş pencere {bicim.saat(w['a'])}–{bicim.saat(w['b'])}")
    return {"kural": 8, "cumle": cumle, "pencere": w,
            "butonlar": [_b("25 dk blok başlat", "blok_bas", True, dk=25) if simdi
                         else _b("Pencereyi al", "pencere_al", True, a=w["a"], b=w["b"])]}


def sec(t: float, etkinlikler: list[dict], dagitici: dict | None = None,
        kapali: list[tuple[float, float]] | None = None, suren: int | None = None, **B) -> dict:
    """İlk uyan kural. B (hepsi isteğe bağlı): elle_blok, tip, yer, bosta_dk, mola_uzat, mola_dondu, veri_eski,
    son_veri, plan, kat_dakikalar, basladim, atla, durum, fark, pencereler, sabah; Ayarlar: mola_pencere, mola_hedef,
    plan_gecikme, daginik_esik."""
    plan, atla = B.get("plan"), B.get("atla") or set()
    pen = B.get("pencereler")
    r = kural1(B.get("elle_blok"))
    r = r or kural2(t, B.get("tip", "ev hafta içi"), B.get("yer"), etkinlikler, B.get("bosta_dk"),
                    B.get("mola_uzat", 0), B.get("mola_dondu", False), B.get("mola_pencere", MOLA_PENCERE),
                    B.get("mola_hedef", MOLA_HEDEF))
    if not r and B.get("veri_eski"):
        return kural0(B.get("son_veri"))
    r = r or kural3(t, plan, B.get("kat_dakikalar"), B.get("basladim"), atla,
                    B.get("plan_gecikme", PLAN_GECIKME_DK))
    r = r or kural4(dagitici, suren, B.get("daginik_esik", KURAL4_EN_AZ))
    r = r or kural5(t, etkinlikler, plan, atla)
    r = r or kural6(plan, pen or [], B.get("sabah", False))
    r = r or kural7(B.get("durum", ""), B.get("fark"), plan_simdi(t, plan, atla), pen or [])
    return r or kural8(t, etkinlikler, kapali, pen)
