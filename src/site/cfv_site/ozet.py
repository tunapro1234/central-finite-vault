"""Özet — cfv.tunapro.xyz ana sayfası (giriş arkası). Her görsel tek cümlelik "ne demek" başlığıyla:

  1. Bugün       canlı: gerçekleşen / tahmin / normal gün birikimli odak, "şu an" çizgisi (dakikada bir yenilenir)
  2. Günler      günlük odak çubukları, hafta/ay/3 ay, ‹ › kaydırma; güne tıkla → o günün zaman şeridi
  3. Hedefler    bu haftanın haftalık hedefleri (data/config/hedefler.json; sağlık hedefleri HARİÇ), taban → hedef çizgisi
  4. Zaman       agent dikkatinin kovalara dağılımı: bu hafta / önceki 4 hafta, tek yığılmış çubuk
  5. Gün tipi    takvim; her gün PC yok / düşük / normal / iyi (normal gün medyanına göre); "oynat" son 3 ayı akıtır
  6. Harita      gün gömmesi: günler noktalar, zamanla kaydırılır
  + Sağlık yalnız bağlantı (sayı yok; sağlık verisi yalnız /saglik'te).

Sunucu her bölümü JS'siz de okunur çizer (başlık + SVG); static/ozet.js gömülü JSON'dan (ozet_veri) canlı/etkileşimli
sürümle değiştirir.

Kaynaklar (salt okunur, cfv.hakem'in okuyucuları): verim gunluk-verim.tsv (+ worktrack gunluk.tsv), worktrack
activity.jsonl (bugün, canlı), odak_bloklari.tsv (saat eğrisi), zihin gunluk.tsv kova dakikaları, etiketli.jsonl
(yalnız gun/kok/dk/neden). Pencere başlığı, mesaj, prompt metni okunmaz/yazılmaz.

CFV_SITE_REQUIRE_SYNTHETIC=1 iken gerçek dosyaların HİÇBİRİ açılmaz: sayfa tohumlu sentetik veriyle ("örnek veri") çizilir.
CSP style-src 'self' → inline stil yok, yalnız sınıflar (static/ozet.css); JS yalnız /static/ozet.js.
"""

from __future__ import annotations

import datetime as dt
import html
import os
import random
import statistics
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ

GUNLER_KISA = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
AYLAR = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
NORMAL_GUN = 28            # "normal" = son 28 PC gününün medyanı
CUBUK_GUN = 14             # Bugün grafiğinde gösterilen geçmiş gün
TAKVIM_HAFTA = 9
DUSUK, IYI = 0.6, 1.25     # gün tipi eşikleri (normalin katı)
BASLANGIC_SAAT = 11        # bundan önce "altında" karşılaştırması yazılmaz (PLAN §4.1 "başlangıç": sabah cezası yok)
AYNI_DK = 5                # tahminle fark bundan küçükse "aynı" (PLAN §4.1)
GORUNEN_HEDEF = 6          # fazlası "diğer hedefler" altında
# zaman grupları: (anahtar, ad, kovalar) — sıra ozet.css k1..k5 sırası (PLAN §5 kategori seti + griler)
GRUPLAR = (("ders", "Ders + öğrenme", ("ders", "ogrenme")), ("uretim", "Üretim", ("uretim",)),
           ("operasyon", "Operasyon", ("operasyon",)), ("review", "Review", ("review",)),
           ("diger", "Diğer (bürokrasi, meta, kişisel)", ("burokrasi", "meta", "kisisel")))
DURUM_SINIF = {"hedefte": "iyi", "sınırda": "iyi", "ilerliyor": "orta", "geride": "kotu", "sınır aşıldı": "kotu",
               "veri yok": "yok"}
# hakem.hedef_durumu'nun durum adları → ekranda görünen ad (PLAN ilke 7: "geride" denmez)
DURUM_AD = {"geride": "tabanda", "sınırda": "sınır içinde"}
# başlık sayımı: (görünen ad, hangi durumlar) — sıralı; listede olmayan durum kendi adıyla sona eklenir
# "tabanda" yalnız alt sınırlı (artır) hedefte; tavanlı hedefte (azalt / sınır) aşım "tavanı aştı" (cfv-main, 5 Ara)
DURUM_GRUP = (("hedefte", ("hedefte", "sınırda")), ("ilerliyor", ("ilerliyor",)), ("tabanda", ("geride",)),
              ("tavanı aştı", ("sınır aşıldı",)))
TAVANLI = ("azalt", "sinir")


def _e(s) -> str:
    return html.escape(str(s))


def sa_dk(dk: float) -> str:
    dk = int(round(dk))
    if dk < 60:
        return f"{dk} dk"
    return f"{dk // 60} sa {dk % 60:02d} dk" if dk % 60 else f"{dk // 60} sa"


def tavan_asti(durum: str, yon: str | None = None) -> bool:
    return durum == "sınır aşıldı" or (durum == "geride" and yon in TAVANLI)


def durum_ad(durum: str, yon: str | None = None) -> str:
    return "tavanı aştı" if tavan_asti(durum, yon) else DURUM_AD.get(durum, durum)


def durum_sinif(durum: str, yon: str | None = None) -> str:
    """Ekran sınıfı; tavan aşımı uyarı renginde ("asti")."""
    return "asti" if tavan_asti(durum, yon) else DURUM_SINIF.get(durum, "yok")


def bicim(olcu: str, v) -> str:
    """hakem.bicim; gün sayısı ondalıksız ("0,0 gün/hf" değil "0 gün/hf")."""
    from cfv import hakem
    if v is not None and hakem.OLCULER.get(olcu, ("", "sa", False))[1] == "gun":
        return f"{int(round(v))} gün/hf"
    return hakem.bicim(olcu, v)


def hafta_gunleri(g: dt.date) -> list[dt.date]:
    p = g - dt.timedelta(days=g.weekday())
    return [p + dt.timedelta(days=i) for i in range(7)]


# ------------------------------------------------------------------------------------------- veri (gerçek)
def gercek_V(bugun: dt.date) -> dict:
    """hakem.olc girdisi (salt okunur): odak/yer, zihin kovaları, etiket, hizalı, okul penceresi, öğrenme.
    Sağlık kaynakları boş bırakılır (sağlık ölçüleri hiç hesaplanmaz)."""
    from cfv import db
    from cfv import hakem
    from cfv_site import gelecek as gl
    wt_dir = db.data_dir() / "processed" / "worktrack"
    odak, yer = hakem.odak_oku(gl.verim_dir() / "gunluk-verim.tsv", wt_dir / "gunluk.tsv")
    zdir = Path(os.environ.get("CFV_ZIHIN", "/srv/cfv/zihin"))
    etiket = Path(os.environ.get("CFV_ZIHIN_ETIKET", str(zdir / ".ara" / "etiketli.jsonl")))
    Z = hakem.zihin_oku(zdir / "gunluk.tsv")
    return {"zihin": Z, "zihin_son": max(Z) if Z else None, "etiket": hakem.etiket_oku(etiket),
            "odak": odak, "odak_son": max(odak) if odak else None, "yer": yer,
            "hizali": hakem.hizali_oku(zdir / "gunluk.tsv", etiket, wt_dir / "odak_bloklari.tsv"),
            "okul": hakem.okul_penceresi(wt_dir / "odak_bloklari.tsv"),
            "uyku": {}, "uyku_son": None, "commit": None, "tik": {}, "tik_snap": None, **ogrenme_V()}


def hedef_tanimlari() -> list[dict]:
    """data/config/hedefler.json, sağlık hedefleri HARİÇ."""
    from cfv import db
    from cfv import hakem
    p = db.data_dir() / "config" / "hedefler.json"
    if not p.is_file():
        return []
    return [h for h in hakem.hedefleri_oku(p) if not h.get("saglik") and h["olcu"] not in hakem.SAGLIK_OLCU]


def hedef_listesi(V: dict, tanim: list[dict], gunler: list[dt.date], bugun: dt.date) -> tuple[list[dict], dict]:
    """Gün listesi için hedef durumları (hakem ile aynı ölçüm). Dönüş: (hedefler, ham ölçüler)."""
    from cfv import hakem
    b = hakem.olc(V, gunler, bugun)
    out = []
    for h in tanim:
        x = hakem.hedef_durumu(h, b.get(h["olcu"]))
        x["metin"] = bicim(h["olcu"], x["deger"])
        x["hedef_metin"] = bicim(h["olcu"], h["hedef"])
        out.append(x)
    return out, b


def gercek_topla(simdi: dt.datetime) -> dict:
    """Gerçek kaynaklar → ctx. Yalnız giriş + şifre varken ve sentetik şartı kapalıyken çağrılır (server.py)."""
    from cfv import db
    from cfv import worktrack_analiz as wa
    from cfv_site import gelecek as gl

    bugun = simdi.date()
    t = simdi.hour + simdi.minute / 60
    wt_dir = db.data_dir() / "processed" / "worktrack"
    V = gercek_V(bugun)
    odak, Z = V["odak"], V["zihin"]
    gunler = {g: {"odak": v} for g, v in odak.items() if g < bugun.isoformat()}
    # bugün: activity.jsonl'den canlı (blok 25 dk'yı doldurunca sayılır; gelecek paneliyle aynı tanım)
    bugun_odak, son = 0.0, None
    try:
        rows = gl.bugun_satirlari(gl.aktivite_path(), bugun)
        G = gl.gerceklesen(rows, bugun, wa.Kategorici(wa.load_extra()))
        bugun_odak = gl.at(gl.birikim(G["odak"]), min(t, 24.0))
        son = G["son"]
    except OSError:
        pass
    # normal gün bu saate kadar: son 28 PC gününün saat eğrisi medyanı
    son28 = sorted(gunler)[-NORMAL_GUN:]
    egri = gl.gecmis([[g, gunler[g]["odak"]] for g in son28], wt_dir / "odak_bloklari.tsv", bugun, NORMAL_GUN)
    simdi_n = [gl.at(p["egri"], t) for p in egri if p["egri"][-1] > 0]
    # hedefler (hakem ile aynı ölçüm; sağlık ölçüleri hiç hesaplanmaz)
    hg = hafta_gunleri(bugun)
    onceki = [hg[0] - dt.timedelta(days=k) for k in range(28, 0, -1)]
    hedefler, b = hedef_listesi(V, hedef_tanimlari(), hg, bugun)
    for x in hedefler:
        if x["olcu"] == "ogrenme_sa" and b.get("_ogrenme_olcu") == "tarz":
            x["aralik"] = ogrenme_aralik(bugun)

    def kova(gs):
        zs = V["zihin_son"]
        gs = [g.isoformat() for g in gs if zs and g.isoformat() <= zs and g.isoformat() in Z]
        return {k: sum(Z[g].get(kv, 0.0) for g in gs for kv in kovs) for k, _, kovs in GRUPLAR}, len(gs)

    kb, nb = kova(hg)
    ko, no = kova(onceki)
    ilk = (bugun - dt.timedelta(days=200)).isoformat()
    kova_gunluk = {g: {k: round(sum(Z[g].get(kv, 0.0) for kv in kovs), 1) for k, _, kovs in GRUPLAR}
                   for g in Z if g >= ilk}
    return {"sentetik": False, "kova_gunluk": kova_gunluk, "bugun": bugun, "t": t, "son": son, "gunler": gunler, "bugun_odak": bugun_odak,
            "normal_simdi": statistics.median(simdi_n) if len(simdi_n) >= 5 else None,
            "hedefler": hedefler, "hedef_gun": b["_n"].get("zihin", 0),
            "kova_bu": kb, "kova_bu_n": nb, "kova_onceki": ko, "kova_onceki_n": no}


def _sa(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def ogrenme_aralik(bugun: dt.date) -> str | None:
    """Öğrenme hedef kartının tek satırı: bu haftanın %90 aralığı, ozet.json'dan YALNIZ ci90_alt_sa/ci90_ust_sa
    (agent_sa ve diğer alanlar okunmaz). Hafta yoksa None."""
    from cfv import ogrenme as og
    d = og.ozet_oku(Path(os.environ.get("CFV_OGRENME", str(og.cikti_dir()))) / "ozet.json")
    y, w, _ = bugun.isocalendar()
    h = ((d.get("haftalar") or {}).get(f"{y}-W{w:02d}") or {})
    a, u = h.get("ci90_alt_sa"), h.get("ci90_ust_sa")
    if not isinstance(a, (int, float)) or not isinstance(u, (int, float)):
        return None
    return f"büyük olasılıkla {_sa(a)}–{_sa(u)} sa"


def ogrenme_V() -> dict:
    """Öğrenme ölçüsü (cfv.ogrenme, konuşma tarzı): hakem.olc V["ogrenme"] varsa ogrenme_sa/ogrenme_ders_pay'ı
    buradan alır, yoksa eski zihin kovası ölçüsüne düşer. Yalnız gunluk.tsv (gün → dk sayıları); ozet.json'daki
    agent_sa (agent adları) okunmaz."""
    from cfv import ogrenme as og
    p = Path(os.environ.get("CFV_OGRENME", str(og.cikti_dir()))) / "gunluk.tsv"
    O = og.gunluk_oku(p)
    return {"ogrenme": O, "ogrenme_son": max((g for g, v in O.items() if not v.get("yarim")), default=None)}


# ------------------------------------------------------------------------------------------- veri (sentetik)
def sentetik_topla(simdi: dt.datetime, seed: int = 7) -> dict:
    """Gerçek dosyaya dokunmadan tohumlu örnek veri (CFV_SITE_REQUIRE_SYNTHETIC=1 ve testler)."""
    rng = random.Random(seed)
    bugun = simdi.date()
    t = simdi.hour + simdi.minute / 60
    gunler = {}
    kova_gunluk = {}
    for k in range(1, 170):
        g = bugun - dt.timedelta(days=k)
        kova_gunluk[g.isoformat()] = {a: round(rng.uniform(5, 90), 1) for a, _, _ in GRUPLAR}
        if rng.random() < 0.12:
            continue                                   # PC'siz gün
        taban = (150 if g.weekday() < 5 else 90) + 40 * (1 - k / 170)
        gunler[g.isoformat()] = {"odak": max(0.0, rng.gauss(taban, 60))}
    pay = min(1.0, max(0.0, (t - 8) / 14))
    hedefler = []
    for ad, olcu, taban, hedef, yon, v, birim in (
            ("Ders", "ders_sa", 1.0, 5.0, "artir", 2.4, "sa"), ("Öğrenme / merak", "ogrenme_sa", 0.7, 2.5, "artir", 0.9, "sa"),
            ("Ders+öğrenme payı", "ogrenme_ders_pay", 0.06, 0.25, "artir", 0.11, "pay"),
            ("Review payı", "review_pay", 0.24, 0.18, "azalt", 0.17, "pay"),
            ("Kısa tepki payı", "kisa_tepki_pay", 0.15, 0.10, "azalt", 0.16, "pay"),
            ("Probot agent saati (sınır)", "probot_sa", 12.8, 12.0, "sinir", 9.5, "sa"),
            ("Bürokrasi payı", "burokrasi_pay", 0.07, 0.05, "azalt", 0.06, "pay")):
        from cfv import hakem
        x = hakem.hedef_durumu({"ad": ad, "olcu": olcu, "taban": taban, "hedef": hedef, "yon": yon}, v)
        x["metin"], x["hedef_metin"] = bicim(olcu, v), bicim(olcu, hedef)
        if olcu == "ogrenme_sa":
            x["aralik"] = "büyük olasılıkla 0,4–1,8 sa"
        hedefler.append(x)
    kb = {"ders": 180, "uretim": 420, "operasyon": 300, "review": 520, "diger": 240}
    ko = {"ders": 600, "uretim": 2100, "operasyon": 1500, "review": 2300, "diger": 900}
    return {"sentetik": True, "kova_gunluk": kova_gunluk, "bugun": bugun, "t": t, "son": t if t > 8 else None, "gunler": gunler,
            "bugun_odak": 150 * pay * 0.8, "normal_simdi": 150 * pay if t > 8 else 0.0,
            "hedefler": hedefler, "hedef_gun": bugun.weekday() + 1,
            "kova_bu": kb, "kova_bu_n": bugun.weekday() + 1, "kova_onceki": ko, "kova_onceki_n": 28}


# ------------------------------------------------------------------------------------------- hesap
def normal_gun(ctx: dict) -> float | None:
    son = [ctx["gunler"][g]["odak"] for g in sorted(ctx["gunler"])[-NORMAL_GUN:]]
    return statistics.median(son) if len(son) >= 5 else None


def gun_tipi(odak: float | None, normal: float | None) -> str:
    if odak is None:
        return "yok"
    if not normal:
        return "normal"
    return "dusuk" if odak < DUSUK * normal else ("iyi" if odak >= IYI * normal else "normal")


def baslik_bugun(ctx: dict, normal: float | None) -> str:
    """Statik yedek başlık (JS'siz). Sayılan odak yokken "0 dk" yazmaz; 11:00'den önce normalin altını söylemez."""
    x, n = ctx["bugun_odak"], ctx["normal_simdi"]
    if ctx["t"] < 7 or x < 1:
        return ("Bugün henüz sayılan odak yok; normal bir gün " + sa_dk(normal) + " odakla biter.") if normal else \
            "Bugün henüz sayılan odak yok."
    s = f"Bugün: {sa_dk(x)} odak"
    if n and n >= 10:
        f = x / n - 1
        if abs(f) < 0.1:
            s += ", bu saate kadar normal civarı"
        elif f > 0 or ctx["t"] >= BASLANGIC_SAAT:
            s += f", bu saate kadar normalin %{abs(f) * 100:.0f} {'üstü' if f > 0 else 'altı'}"
    return s + "."


_EK = {0: "ı", 1: "i", 2: "si", 3: "ü", 4: "ü", 5: "i", 6: "sı", 7: "si", 8: "i", 9: "u"}
_EK_ON = {10: "u", 20: "si", 30: "u", 40: "ı", 50: "si", 60: "ı", 70: "i", 80: "i", 90: "ı"}


def iyelik(n: int) -> str:
    """'2'si', '3'ü', '10'u' — sayının okunuşuna göre iyelik eki."""
    ek = _EK[n % 10] if n % 10 or n == 0 else _EK_ON.get(n % 100, "ü")
    return f"{n}'{ek}"


def hedef_sayimi(hd: list[dict]) -> list[tuple[str, int]]:
    """[(görünen ad, sayı)] — her hedef tam bir kez sayılır (toplam = len(hd)); "veri yok" en sonda."""
    grup = {d: ad for ad, ds in DURUM_GRUP for d in ds}
    say: dict[str, int] = {}
    for x in hd:
        ad = "tavanı aştı" if tavan_asti(x["durum"], x.get("yon")) else grup.get(x["durum"]) or durum_ad(x["durum"])
        say[ad] = say.get(ad, 0) + 1
    sira = [ad for ad, _ in DURUM_GRUP] + sorted(k for k in say if k not in {a for a, _ in DURUM_GRUP} and k != "veri yok")
    return [(ad, say[ad]) for ad in sira + ["veri yok"] if say.get(ad)]


def baslik_hedef(hd: list[dict]) -> str:
    if not hd:
        return "Hedef dosyası yok."
    s = hedef_sayimi(hd)
    if all(ad == "veri yok" for ad, _ in s):
        return "Bu hafta hedefler için veri yok."
    p = [f"{iyelik(n)} {ad}" for ad, n in s if ad != "veri yok"]
    p += [f"{iyelik(n)} için veri yok" for ad, n in s if ad == "veri yok"]
    return f"Bu hafta {len(hd)} hedefin " + ", ".join(p) + "."


def paylar(k: dict) -> dict:
    top = sum(k.values())
    return {a: (v / top if top else 0.0) for a, v in k.items()}


def baslik_zaman(ctx: dict) -> str:
    p = paylar(ctx["kova_bu"])
    if not sum(ctx["kova_bu"].values()):
        return "Bu hafta için zihin verisi yok."
    ad = dict((k, a) for k, a, _ in GRUPLAR)
    en = max((k for k in p if k != "diger"), key=lambda k: p[k])
    s = f"Bu hafta agent dikkatinin en büyük payı {ad[en].lower()} (%{p[en] * 100:.0f})"
    if en != "ders":
        s += f"; ders + öğrenme %{p['ders'] * 100:.0f}"
    po = paylar(ctx["kova_onceki"])
    if sum(ctx["kova_onceki"].values()):
        f = (p["ders"] - po["ders"]) * 100
        if abs(f) >= 2:
            s += f", önceki 4 haftaya göre {abs(f):.0f} puan {'yukarıda' if f > 0 else 'aşağıda'}"
    return s + "."


def takvim(ctx: dict, normal: float | None) -> list[list[tuple[dt.date, str]]]:
    """Haftalar (eski → yeni), her biri 7 gün (Pzt..Paz) → (gün, tip). Gelecek günler 'gelecek', bugün 'bugun'."""
    bas = hafta_gunleri(ctx["bugun"])[0] - dt.timedelta(weeks=TAKVIM_HAFTA - 1)
    out = []
    for w in range(TAKVIM_HAFTA):
        hafta = []
        for i in range(7):
            g = bas + dt.timedelta(days=7 * w + i)
            if g > ctx["bugun"]:
                tip = "gelecek"
            elif g == ctx["bugun"]:
                tip = "bugun"
            else:
                v = ctx["gunler"].get(g.isoformat())
                tip = gun_tipi(v["odak"] if v else None, normal)
            hafta.append((g, tip))
        out.append(hafta)
    return out


def baslik_takvim(T: list, ctx: dict) -> str:
    say = {}
    for h in T:
        for _, tip in h:
            say[tip] = say.get(tip, 0) + 1
    bu = {}
    for _, tip in T[-1]:
        bu[tip] = bu.get(tip, 0) + 1
    s = f"Son {TAKVIM_HAFTA} haftada {say.get('iyi', 0)} iyi, {say.get('dusuk', 0)} düşük gün"
    if say.get("yok"):
        s += f" ve {say['yok']} PC'siz gün"
    return s + f"; bu hafta {bu.get('iyi', 0)} iyi gün."


# ------------------------------------------------------------------------------------------- çizim
def iki(fn, *a) -> str:
    """Aynı grafiğin geniş (masaüstü) ve dar (mobil) çizimi; CSS 640 px'te birini gizler."""
    return fn(*a, W=720, cls="genis") + fn(*a, W=360, cls="dar")


def svg_bugun(ctx: dict, normal: float | None, W: int, cls: str) -> str:
    gunler = [ctx["bugun"] - dt.timedelta(days=k) for k in range(CUBUK_GUN, 0, -1)] + [ctx["bugun"]]
    deg = [(ctx["gunler"].get(g.isoformat()) or {}).get("odak") for g in gunler[:-1]] + [ctx["bugun_odak"]]
    H, SOL, ALT, UST = 190, 42, 26, 14
    ymax = max([v or 0 for v in deg] + [normal or 0, ctx["normal_simdi"] or 0, 60])
    ymax = 60 * (int(ymax // 60) + 1)
    n = len(gunler)
    adim = (W - SOL - 4) / n
    bw = max(4.0, adim * 0.62)

    def Y(v):
        return UST + (1 - v / ymax) * (H - UST - ALT)

    o = [f'<svg class="grafik {cls}" viewBox="0 0 {W} {H}" role="img" aria-label="Son {CUBUK_GUN} gün ve bugün, günlük odak">']
    for v in range(0, ymax + 1, 60 if ymax <= 300 else 120):
        o.append(f'<line class="izgara" x1="{SOL}" x2="{W}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="eksen" x="{SOL - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{v // 60} sa</text>')
    for i, (g, v) in enumerate(zip(gunler, deg)):
        x = SOL + adim * i + (adim - bw) / 2
        son = i == n - 1
        if v is None:
            o.append(f'<rect class="bos" x="{x:.1f}" y="{Y(0) - 2:.1f}" width="{bw:.1f}" height="2"><title>{g.day} '
                     f'{AYLAR[g.month - 1]}: PC yok</title></rect>')
        else:
            h = max(1.0, Y(0) - Y(v))
            o.append(f'<rect class="{"cubuk-bugun" if son else "cubuk"}" x="{x:.1f}" y="{Y(v):.1f}" width="{bw:.1f}" '
                     f'height="{h:.1f}" rx="2"><title>{"Bugün" if son else f"{g.day} {AYLAR[g.month - 1]}"}: '
                     f'{sa_dk(v)}</title></rect>')
        if son or i % (2 if W > 500 else 4) == 0:
            o.append(f'<text class="eksen{" guclu" if son else ""}" x="{x + bw / 2:.1f}" y="{H - 8}" text-anchor="middle">'
                     f'{"bugün" if son else GUNLER_KISA[g.weekday()]}</text>')
    if ctx["normal_simdi"] and ctx["t"] >= 7 and ctx["t"] < 24:
        x = SOL + adim * (n - 1) + (adim - bw) / 2
        y = Y(ctx["normal_simdi"])
        o.append(f'<line class="simdi-normal" x1="{x - 3:.1f}" x2="{x + bw + 3:.1f}" y1="{y:.1f}" y2="{y:.1f}">'
                 f'<title>Normal bir gün bu saate kadar {sa_dk(ctx["normal_simdi"])}</title></line>')
    if normal:
        o.append(f'<line class="normal" x1="{SOL}" x2="{W}" y1="{Y(normal):.1f}" y2="{Y(normal):.1f}"/>')
    o.append("</svg>")
    return "".join(o)


def svg_hedefler(hd: list[dict], W: int, cls: str) -> str:
    """Her hedef bir satır: kendi ölçeğinde taban (gri çentik) → hedef (koyu çentik), bu hafta (durum renkli nokta)."""
    dar = W < 500
    satir = 50 if dar else 40
    SOL = 0 if dar else 230
    SAG = 150 if not dar else 84
    ek = [18 if dar and x.get("aralik") else 0 for x in hd]      # mobilde aralık satırı çubuğun altına
    H = satir * len(hd) + sum(ek) + 6
    o = [f'<svg class="grafik {cls}" viewBox="0 0 {W} {H}" role="img" aria-label="Haftalık hedefler">']
    for i, x in enumerate(hd):
        y0 = i * satir + sum(ek[:i])
        yb = y0 + (30 if dar else satir / 2)                     # çubuk satırı
        vals = [v for v in (x["taban"], x["hedef"], x["deger"]) if v is not None]
        vmax = max(vals) * 1.15 or 1.0
        x0, x1 = SOL, W - SAG

        def X(v):
            return x0 + (v / vmax) * (x1 - x0)

        sinif = durum_sinif(x["durum"], x.get("yon"))
        dad = durum_ad(x["durum"], x.get("yon"))
        ty = y0 + 13 if dar else yb + 4
        o.append(f'<text class="h-ad" x="0" y="{ty:.1f}">{_e(x["ad"])}</text>')
        if x.get("aralik"):
            o.append(f'<text class="h-aralik" x="0" y="{yb + (22 if dar else 16):.1f}">{_e(x["aralik"])}</text>')
        o.append(f'<line class="h-iz" x1="{x0}" x2="{x1}" y1="{yb:.1f}" y2="{yb:.1f}"/>')
        if x["taban"] is not None:
            o.append(f'<line class="h-taban" x1="{X(x["taban"]):.1f}" x2="{X(x["taban"]):.1f}" y1="{yb - 6:.1f}" '
                     f'y2="{yb + 6:.1f}"><title>taban (önceki 4 hafta)</title></line>')
        o.append(f'<line class="h-hedef" x1="{X(x["hedef"]):.1f}" x2="{X(x["hedef"]):.1f}" y1="{yb - 8:.1f}" '
                 f'y2="{yb + 8:.1f}"><title>hedef {_e(x["hedef_metin"])}</title></line>')
        if x["deger"] is not None:
            if x["taban"] is not None:
                o.append(f'<line class="h-yol {sinif}" x1="{X(x["taban"]):.1f}" x2="{X(x["deger"]):.1f}" '
                         f'y1="{yb:.1f}" y2="{yb:.1f}"/>')
            o.append(f'<circle class="h-nokta {sinif}" cx="{X(x["deger"]):.1f}" cy="{yb:.1f}" r="6">'
                     f'<title>{_e(x["ad"])}: {_e(x["metin"])} ({_e(dad)})</title></circle>')
        if dar:
            o.append(f'<text class="h-deger" x="{W}" y="{ty:.1f}" text-anchor="end">{_e(x["metin"])}</text>'
                     f'<text class="h-alt {sinif}" x="{W}" y="{yb + 4:.1f}" text-anchor="end">{_e(dad)}</text>')
        else:
            o.append(f'<text class="h-deger" x="{W}" y="{yb - 1:.1f}" text-anchor="end">{_e(x["metin"])}</text>'
                     f'<text class="h-alt {sinif}" x="{W}" y="{yb + 13:.1f}" text-anchor="end">{_e(dad)} · '
                     f'hedef {_e(x["hedef_metin"])}</text>')
    o.append("</svg>")
    return "".join(o)


def svg_zaman(ctx: dict, W: int, cls: str) -> str:
    dar = W < 500
    SOL = 0 if dar else 156
    satir = 58 if dar else 46
    H = satir * 2 + 4
    bars = (("Bu hafta", ctx["kova_bu"], ctx["kova_bu_n"]), ("Önceki 4 hafta", ctx["kova_onceki"], ctx["kova_onceki_n"]))
    o = [f'<svg class="grafik {cls}" viewBox="0 0 {W} {H}" role="img" aria-label="Agent dikkati kovalara göre">']
    for i, (ad, k, n) in enumerate(bars):
        y = i * satir + (20 if dar else 8)
        bh = 26
        ty = y - 6 if dar else y + bh / 2 + 4
        o.append(f'<text class="z-ad" x="0" y="{ty:.1f}">{ad}<tspan class="z-n"> · {n} gün</tspan></text>')
        p = paylar(k)
        x = SOL
        gen = W - SOL
        for j, (key, gad, _) in enumerate(GRUPLAR):
            w = p[key] * gen
            if w <= 0:
                continue
            ww = max(0.0, w - 2)
            o.append(f'<rect class="k{j + 1}" x="{x:.1f}" y="{y}" width="{ww:.1f}" height="{bh}">'
                     f'<title>{_e(gad)}: %{p[key] * 100:.0f} ({sa_dk(k[key] / max(1, n))}/gün)</title></rect>')
            if ww >= 34:
                o.append(f'<text class="z-etk{" koyu" if j in (3, 4) else ""}" x="{x + ww / 2:.1f}" y="{y + bh / 2 + 4:.1f}" '
                         f'text-anchor="middle">%{p[key] * 100:.0f}</text>')
            x += w
    o.append("</svg>")
    return "".join(o)


def svg_takvim(T: list, W: int, cls: str) -> str:
    dar = W < 500
    SOL = 30
    UST = 18
    kare = min(30.0, (W - SOL) / TAKVIM_HAFTA - 4)
    ara = 4
    H = UST + 7 * (kare + ara)
    o = [f'<svg class="grafik {cls}" viewBox="0 0 {W if not dar else SOL + TAKVIM_HAFTA * (kare + ara)} {H:.0f}" '
         f'role="img" aria-label="Gün tipi takvimi">']
    for i in range(7):
        if i % 2 == 0:
            o.append(f'<text class="eksen" x="0" y="{UST + i * (kare + ara) + kare / 2 + 4:.1f}">{GUNLER_KISA[i]}</text>')
    AD = {"yok": "PC yok", "dusuk": "düşük", "normal": "normal", "iyi": "iyi", "bugun": "bugün (sürüyor)", "gelecek": ""}
    for w, hafta in enumerate(T):
        x = SOL + w * (kare + ara)
        g0 = hafta[0][0]
        if w == 0 or g0.day <= 7:
            o.append(f'<text class="eksen" x="{x:.1f}" y="11">{AYLAR[g0.month - 1]}</text>')
        for i, (g, tip) in enumerate(hafta):
            y = UST + i * (kare + ara)
            o.append(f'<rect class="t-{tip}" x="{x:.1f}" y="{y:.1f}" width="{kare:.1f}" height="{kare:.1f}" rx="4">'
                     + (f'<title>{g.day} {AYLAR[g.month - 1]}: {AD[tip]}</title>' if tip != "gelecek" else "") + "</rect>")
    o.append("</svg>")
    return "".join(o)


# ------------------------------------------------------------------------------------------- sayfa
def baslik_harita(H: dict, bugun: dt.date) -> str:
    nok = [x for x in H.get("noktalar", []) if x["g"] >= (bugun - dt.timedelta(days=30)).isoformat()]
    if not nok:
        return "Gün haritası için veri yok."
    say: dict[int, int] = {}
    for x in nok:
        say[x["c"]] = say.get(x["c"], 0) + 1
    c = max(say, key=say.get)
    ad = H["kumeler"][c] if c < len(H["kumeler"]) else f"küme {c + 1}"
    return f"Son 30 günün {iyelik(say[c])} “{ad}” tipinde; benzer günler haritada yan yana."


def sayfa(ctx: dict, v: dict | None = None) -> str:
    """v: ozet_veri.veri(...) — verilirse sayfaya gömülür ve ozet.js canlı sürümü çizer; yoksa yalnız statik sayfa."""
    normal = normal_gun(ctx)
    T = takvim(ctx, normal)
    hd = ctx["hedefler"]
    gor, diger = hd[:GORUNEN_HEDEF], hd[GORUNEN_HEDEF:]
    bg = ctx["bugun"]
    hg = hafta_gunleri(bg)
    bu_h = [ctx["gunler"][g.isoformat()]["odak"] for g in hg if g < bg and g.isoformat() in ctx["gunler"]]
    gun_bas = (f"Bu hafta PC günlerinde ortalama {sa_dk(sum(bu_h) / len(bu_h))} odak"
               + (f"; normal gün {sa_dk(normal)}." if normal else ".")) if bu_h else (
        f"Normal gün {sa_dk(normal)} odak (son {NORMAL_GUN} PC gününün medyanı)." if normal else "Günlük odak.")
    cn = (v or {}).get("canli") or {}
    bugun_bas = cn.get("baslik") or baslik_bugun(ctx, normal)
    son = cn.get("son", ctx.get("son"))
    veri_not = (f"son veri {int(son):02d}:{int(round(son % 1 * 60)) % 60:02d}" if son else "bugün için veri yok")
    kisim = "kısmi hafta, " if bg.weekday() < 6 else ""
    leg_z = "".join(f'<span><i class="k{j + 1}"></i>{_e(a)}</span>' for j, (_, a, _) in enumerate(GRUPLAR))
    diger_html = ""
    if diger:
        diger_html = ("<details><summary>Diğer hedefler (" + str(len(diger)) + ")</summary>"
                      + iki(svg_hedefler, diger) + "</details>")
    tag = '<span class="tag">örnek veri</span>' if ctx["sentetik"] else ""
    H = (v or {}).get("harita") or {"noktalar": [], "kumeler": []}
    gomulu = ""
    if v is not None:
        from cfv_site.ozet_veri import gom
        gomulu = (f'<script type="application/json" id="ozet-veri">{gom(v)}</script>\n'
                  '<script src="/static/ozet.js" defer></script>')
    leg_t = ('<span><i class="t-yok"></i>PC yok</span><span><i class="t-dusuk"></i>düşük</span>'
             '<span><i class="t-normal"></i>normal</span><span><i class="t-iyi"></i>iyi</span>')
    return f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>CFV Özet</title>
<link rel="stylesheet" href="/static/tokens.css">
<link rel="stylesheet" href="/static/ozet.css">
{gomulu}</head><body>
<header class="ust"><a class="marka" href="/">CFV</a>{tag}
<nav><a class="on" href="/">Özet</a><a href="/saglik">Sağlık</a><a href="#ayrinti">Ayrıntı</a></nav></header>
<main>
<section id="b-bugun" data-bolum="bugun">
<p class="ust-etiket">Bugün<span class="canli-nokta" hidden></span></p>
<h2>{_e(bugun_bas)}</h2>
<p class="not">{_e(veri_not)}</p>
<div class="kutu"></div>
</section>
<section id="b-gunler" data-bolum="gunler">
<p class="ust-etiket">Günler</p>
<h2>{_e(gun_bas)}</h2>
<p class="not">Her çubuk bir günün PC odağı; renk gün tipi. Kesik çizgi normal gün.</p>
<div class="kutu">{iki(svg_bugun, ctx, normal)}</div>
<div class="gun-panel" hidden></div>
</section>
<section id="b-hedef" data-bolum="hedef">
<p class="ust-etiket">Hedefler</p>
<h2>{_e(baslik_hedef(hd))}</h2>
<p class="not">{kisim}{ctx["hedef_gun"]} günlük veri; saatler haftalık eşdeğer. Gri çentik taban (önceki 4 hafta), koyu çentik hedef.</p>
<div class="kutu">{iki(svg_hedefler, gor) if gor else '<p class="not">Hedef yok.</p>'}</div>
{diger_html}
</section>
<section id="b-zaman" data-bolum="zaman">
<p class="ust-etiket">Zaman</p>
<h2>{_e(baslik_zaman(ctx))}</h2>
<p class="not">Agent oturumlarına verilen dikkat, iş türüne göre (zihin kovaları).</p>
<div class="kutu">{iki(svg_zaman, ctx)}</div>
<div class="gosterge">{leg_z}</div>
</section>
<section id="b-takvim" data-bolum="takvim">
<p class="ust-etiket">Gün tipi</p>
<h2>{_e(baslik_takvim(T, ctx))}</h2>
<p class="not">Her kare bir gün. Normal gün = son {NORMAL_GUN} PC gününün odak medyanı{f" ({sa_dk(normal)})" if normal else ""};
düşük &lt; %{DUSUK * 100:.0f}, iyi ≥ %{IYI * 100:.0f}.</p>
<div class="kutu">{iki(svg_takvim, T)}</div>
<div class="gosterge">{leg_t}<span><i class="t-bugun"></i>bugün</span></div>
<div class="gun-panel" hidden></div>
</section>
<section id="b-harita" data-bolum="harita">
<p class="ust-etiket">Harita</p>
<h2>{_e(baslik_harita(H, bg))}</h2>
<p class="not">Her nokta bir gün; birbirine benzeyen günler (yer, ritim, iş türü) yakın düşer. Kaydırıcıyla zamanda gez.</p>
<div class="kutu"><p class="not">Harita etkileşimli; JavaScript gerekir.</p></div>
</section>
<section class="kartlar">
<a class="kart" href="/saglik"><b>Sağlık →</b><span>kilo, kalori, uyku, sinir skoru</span></a>
</section>
<section id="ayrinti">
<h2>Ayrıntı</h2>
<ul class="liste">
<li><a href="/veri">Veri haritası</a> <span>hangi kaynakta ne kadar veri var, dönem dönem</span></li>
<li><a href="/zaman">Zaman çizgisi ve kişi ağı</a> <span>fotoğraf, takvim, kişiler; eşleşmeler</span></li>
<li><a href="/ayrinti/bugun-model-vs-ben.html">Bugün: model vs ben</a> <span>gün içi odak eğrisi, tahminler</span></li>
<li><a href="/ayrinti/boyle-devam-edersen.html">Böyle devam edersen</a> <span>30 günlük gidiş, hedefe hizalı odak</span></li>
</ul>
</section>
</main>
<div class="ipucu" role="tooltip" hidden></div>
<footer>cfv · yalnız sayılar ve kategoriler</footer>
</body></html>
"""


def topla(simdi: dt.datetime | None = None, sentetik: bool = True) -> dict:
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    return sentetik_topla(simdi) if sentetik else gercek_topla(simdi)
