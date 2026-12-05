"""Özet sayfasının canlı/etkileşimli katmanı için JSON verisi (static/ozet.js tüketir).

  veri(ctx)          sayfaya gömülen ilk veri: günler (odak, tip, küme, kovalar), hedefler, zaman, harita, bugün
  canli(simdi, s)    Bugün kartı (dakikada bir /api/ozet/bugun): gerçekleşen / tahmin / normal birikimli eğriler
  gun_detay(g, s)    bir günün zaman şeridi (/api/ozet/gun?g=…): odak blokları + kova dağılımı
  harita(s)          gün gömmesi (/srv/cfv/embed): günler 2B noktalar + küme adları

Gizlilik: yalnız sayı, kategori ve küme ADI. Küme notları (uyku içerir) okunmaz; pencere başlığı/mesaj/prompt metni yok.
Sağlık verisi bu modülde hiç yok (yalnız /saglik). s=True (sentetik) iken gerçek dosyaların hiçbiri açılmaz.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import statistics
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site import ozet

N = 97                     # çeyrek saatlik birikim noktası (00:00 … 24:00)
OYNAT_GUN = 91             # "oynat": son 3 ay
TUR_AD = {"agent": "agent", "terminal": "terminal", "iletisim": "iletişim", "is-probot": "Probot işi",
          "web-diger": "web", "web-bos": "web", "toplanti": "toplantı", "belge": "belge", "cad-3d": "CAD",
          "kayit-uzak": "uzak kayıt", "odak": "odak"}


def _yuvarla(xs, n=1):
    return [None if x is None else round(x, n) for x in xs]


def _ornekle(F: list[float]) -> list[float]:
    """Eşit aralıklı birikim (25 ya da 97 nokta) → 97 nokta."""
    from cfv_site.gelecek import at
    return [at(F, k / 4) for k in range(N)]


def env_yol(ad: str, vars_: str) -> Path:
    return Path(os.environ.get(ad, vars_))


# ------------------------------------------------------------------------------------------- harita
def harita(sentetik: bool, bugun: dt.date | None = None) -> dict:
    if sentetik:
        return _harita_sentetik(bugun or dt.date.today())
    kok = env_yol("CFV_EMBED", "/srv/cfv/embed")
    p = kok / "sonuc" / "gun_koordinat_R.tsv"
    if not p.is_file():
        return {"noktalar": [], "kumeler": []}
    satir = p.read_text(encoding="utf-8").splitlines()
    bas = satir[0].split("\t")
    i_x, i_y, i_t, i_g = bas.index("umap_x"), bas.index("umap_y"), bas.index("tip"), bas.index("guven")
    nok = []
    for ln in satir[1:]:
        c = ln.split("\t")
        try:
            nok.append({"g": c[0], "x": round(float(c[i_x]), 3), "y": round(float(c[i_y]), 3), "c": int(c[i_t]),
                        "gv": round(float(c[i_g]), 2)})
        except (ValueError, IndexError):
            continue
    adlar = {}
    ip = kok / "isim.json"
    if ip.is_file():
        R = json.loads(ip.read_text(encoding="utf-8")).get("R", {})
        adlar = {int(k): v for k, v in R.items() if k.isdigit()}          # yalnız ad; "_not" alanları okunmaz
    n = max([x["c"] for x in nok], default=-1) + 1
    return {"noktalar": nok, "kumeler": [adlar.get(i, f"küme {i + 1}") for i in range(n)]}


SENTETIK_KUME = ["okul günü", "uzun ev odağı", "dağınık ev günü", "dışarı günü", "yoldan agent", "gece kuşu",
                 "sınav günü"]


def _harita_sentetik(bugun: dt.date) -> dict:
    rng = random.Random(11)
    merk = [(rng.uniform(-6, 6), rng.uniform(-5, 5)) for _ in SENTETIK_KUME]
    nok = []
    for k in range(155, 0, -1):
        g = bugun - dt.timedelta(days=k)
        c = (g.weekday() + (k // 23)) % len(SENTETIK_KUME) if rng.random() < 0.8 else rng.randrange(len(SENTETIK_KUME))
        drift = (155 - k) / 155 * 2.5                       # zamanla haritada kayma
        mx, my = merk[c]
        nok.append({"g": g.isoformat(), "x": round(mx + drift + rng.gauss(0, 0.9), 3),
                    "y": round(my - drift * 0.6 + rng.gauss(0, 0.9), 3), "c": c, "gv": round(rng.uniform(0.6, 1), 2)})
    return {"noktalar": nok, "kumeler": SENTETIK_KUME}


# ------------------------------------------------------------------------------------------- bugün (canlı)
def fark_hesapla(odak: float, t: float, tahmin_simdi: float | None, normal_simdi: float | None) -> dict | None:
    """Bugün kartının TEK karşılaştırması: başlık da grafik etiketi de bunu yazar (tek kaynak, tek yuvarlama).
    dk = round(odak − referans) tam dakika. Sayılan odak yokken ya da 11:00'den önce altındaysa None (sabah cezası yok)."""
    ref, ad = (tahmin_simdi, "tahmin") if tahmin_simdi else (normal_simdi, "normal")
    if odak < 1 or not ref or ref < 10:
        return None
    dk = int(round(odak - ref))
    if dk < 0 and t < ozet.BASLANGIC_SAAT:
        return None
    return {"dk": dk, "ref": ad, "ayni": abs(dk) < ozet.AYNI_DK}


def fark_metni(f: dict) -> str:
    """'tahminin 1 sa 02 dk altında' · 'normal günün 20 dk üstünde' · 'tahminle aynı' ("geride" denmez)."""
    if f["ayni"]:
        return "tahminle aynı" if f["ref"] == "tahmin" else "normal günle aynı"
    ad = "tahminin" if f["ref"] == "tahmin" else "normal günün"
    return f"{ad} {ozet.sa_dk(abs(f['dk']))} {'üstünde' if f['dk'] > 0 else 'altında'}"


def _baslik_canli(odak: float, t: float, son: float | None, fark: dict | None, tahmin_son: float | None) -> str:
    if t < 7 or odak < 1:
        bas = "Bugün henüz laptop verisi yok" if son is None and t >= 7 else "Bugün henüz sayılan odak yok"
        if tahmin_son:
            return f"{bas}; tahmin günün {ozet.sa_dk(tahmin_son)} odakla biteceğini söylüyor."
        return bas + "."
    s = f"Bugün şu ana kadar {ozet.sa_dk(odak)} odak"
    if fark:
        s += ", " + fark_metni(fark)
    return s + "."


def canli(simdi: dt.datetime | None = None, sentetik: bool = True, sayilir: tuple = ()) -> dict:
    """sayilir: "Bu iş sayılır" ile o gün odak sayılan kategoriler (yalnız gerçek veri; kayit.durum'dan)."""
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    d = _canli_sentetik(simdi) if sentetik else _canli_gercek(simdi, sayilir)
    t = d["t"]
    tg = min(t, d["son"]) if d.get("son") is not None else t
    from cfv_site.gelecek import at
    odak = at(d["gercek"], tg) if d["gercek"] else 0.0
    ta = d.get("tahmin")
    d["odak"] = round(odak, 1)
    # karşılaştırma verinin geldiği ana (tg) göre: tahmin/normal o saatteki değeriyle (grafikteki noktalarla aynı an)
    d["tahmin_simdi"] = round(at(ta["egri"], tg), 1) if ta else None
    d["normal_simdi"] = round(at(d["normal"], tg), 1) if d.get("normal") else None
    d["fark"] = fark_hesapla(odak, t, d["tahmin_simdi"], d["normal_simdi"])
    if d["fark"]:
        d["fark"]["t"] = round(tg, 3)
    d["baslik"] = _baslik_canli(odak, t, d.get("son"), d["fark"], ta["nokta"] if ta else None)
    d["saat"] = f"{simdi.hour:02d}:{simdi.minute:02d}"
    # gerçekleşen eğri: yalnız veri anına kadar (sonrası null → çizgi orada biter)
    kes = int(tg * 4)
    d["gercek"] = [round(v, 1) if i <= kes else None for i, v in enumerate(d["gercek"])]
    for k in ("normal",):
        d[k] = _yuvarla(d[k]) if d.get(k) else None
    if ta:
        for k in ("egri", "lo", "hi"):
            ta[k] = _yuvarla(ta[k])
        ta["nokta"] = round(ta["nokta"], 1)
    return d


def _canli_gercek(simdi: dt.datetime, sayilir: tuple = ()) -> dict:
    from cfv import worktrack_analiz as wa
    from cfv_site import gelecek as gl

    gun = simdi.date()
    t = simdi.hour + simdi.minute / 60
    out = {"t": round(t, 3), "son": None, "gercek": [0.0] * N, "normal": None, "tahmin": None, "guncel": [],
           "bloklar": []}
    from cfv_site.kokpit import sayan
    cat = sayan(wa.Kategorici(wa.load_extra()), sayilir)
    try:
        tum = gl.bugun_satirlari(gl.aktivite_path(), gun, onceki=8)
    except OSError:
        tum = []
    d0 = gl._gun0(gun)
    rows = [r for r in tum if float(r["start"]) >= d0 - 6 * 3600]
    G = gl.gerceklesen(rows, gun, cat)
    out["gercek"] = gl.birikim(G["odak"])
    out["son"] = None if G["son"] is None else round(min(G["son"], t), 3)
    bl = gl.odak_bloklari(tum, cat)
    out["bloklar"] = [{"a": round((max(s, d0) - d0) / 3600, 3), "b": round((min(e, d0 + 86400) - d0) / 3600, 3),
                       "dk": round((min(e, d0 + 86400) - max(s, d0)) * o / 60, 1), "tur": "odak"}
                      for s, e, o in bl if e > d0 and s < d0 + 86400]
    tp = gl.tahmin_dir() / "donmus" / f"{gun.isoformat()}.json"
    P = {}
    if tp.is_file():
        T = gl.tahmin_oku(tp)
        P = T["panel"]
        F = _ornekle(gl.profil(P.get("saat_profili") or gl.verim_dir() / "saat-profili.tsv", T["yer"], T["misafir"]))
        lo, hi = T["odak"]
        out["tahmin"] = {"ad": T["kiyas"][0][3] if T.get("kiyas") else "tahmin", "nokta": T["nokta"],
                         "egri": [T["nokta"] * f for f in F], "lo": [lo * f for f in F], "hi": [hi * f for f in F]}
        gecmis7 = [gun - dt.timedelta(days=k) for k in range(1, 8)]
        s7 = gl.son7_saat(bl, gun, gl.gecerli_gunler(tum, gecmis7, gl.verim_dir() / "gunluk-verim.tsv"))
        out["guncel"] = [{"saat": x["saat"], "tahmin": round(x["tahmin"], 1)}
                         for x in gl.gun_ici(bl, s7, gun, t, G["son"], T["misafir"])]
    try:
        past = gl.gecmis(P.get("gecmis_odak") or gl.tahmin_dir() / "ozellikler.tsv", wa.out_dir() / "odak_bloklari.tsv",
                         gun, ozet.NORMAL_GUN)
    except OSError:
        past = []
    past = [p for p in past if p["egri"][-1] > 0]
    if len(past) >= 5:
        E = [_ornekle(p["egri"]) for p in past]
        out["normal"] = [statistics.median(e[k] for e in E) for k in range(N)]
    return out


def _profil_sentetik() -> list[float]:
    w = [0.0] * 24
    for h, v in ((9, .5), (10, 1), (11, 1), (12, .6), (13, .4), (14, .9), (15, 1), (16, .9), (17, .6), (18, .3),
                 (20, .5), (21, .7), (22, .5), (23, .2)):
        w[h] = v
    tot = sum(w)
    F = [0.0]
    for h in range(24):
        F.append(F[-1] + w[h] / tot)
    return _ornekle(F)


MOLA_SENTETIK = (12.5, 13.5)      # sentetik günlerin öğle arası (blok yok; kural 2 önizlemesi)


def _canli_sentetik(simdi: dt.datetime) -> dict:
    rng = random.Random(simdi.date().toordinal())
    t = simdi.hour + simdi.minute / 60
    F = _profil_sentetik()
    nokta, normal_son = 210.0, 190.0
    hiz = rng.uniform(0.75, 1.25)
    bloklar = []
    h = 9.0
    while h < min(t, 23.5):
        if MOLA_SENTETIK[0] - 0.4 < h < MOLA_SENTETIK[1]:
            h = MOLA_SENTETIK[1]
            continue
        uz = rng.uniform(0.5, 1.6)
        if rng.random() < 0.7:
            b = min(h + uz, t, MOLA_SENTETIK[0] if h < MOLA_SENTETIK[0] else 99)
            if b - h >= 25 / 60:
                bloklar.append({"a": round(h, 3), "b": round(b, 3), "dk": round((b - h) * 60 * rng.uniform(.7, 1), 1),
                                "tur": "odak"})
        h += uz + rng.uniform(0.2, 1.0)
    # gerçekleşen eğri bloklardan (gerçek veride de ikisi aynı focus_blocks'tan): büyük sayı = blokların toplamı
    gercek = []
    for k in range(N):
        sa = k / 4
        gercek.append(sum(b["dk"] * max(0.0, min(1.0, (sa - b["a"]) / (b["b"] - b["a"]))) for b in bloklar))
    return {"t": round(t, 3), "son": round(t, 3) if t > 8 else None, "gercek": gercek,
            "normal": [normal_son * f for f in F], "bloklar": bloklar,
            "tahmin": {"ad": "son 7 gün", "nokta": nokta, "egri": [nokta * f for f in F],
                       "lo": [nokta * 0.75 * f for f in F], "hi": [nokta * 1.25 * f for f in F]},
            "guncel": [{"saat": 12, "tahmin": round(nokta * hiz, 1)}] if t >= 12 else [], "sentetik": True}


# ------------------------------------------------------------------------------------------- gün ayrıntısı
def _kova_gun(Z: dict, g: str) -> dict | None:
    if g not in Z:
        return None
    return {k: round(sum(Z[g].get(kv, 0.0) for kv in kovs), 1) for k, _, kovs in ozet.GRUPLAR}


def gun_detay(g: dt.date, sentetik: bool, ctx: dict | None = None, simdi: dt.datetime | None = None) -> dict:
    """Bir günün zaman şeridi: PC odak blokları (saat, dk, baskın uygulama türü) + agent dikkati kovaları."""
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    if g > simdi.date():
        raise ValueError("gelecek gün")
    if sentetik:
        return _gun_sentetik(g)
    from cfv import db
    from cfv import hakem
    wt = db.data_dir() / "processed" / "worktrack" / "odak_bloklari.tsv"
    bloklar = []
    if g == simdi.date():
        bloklar = canli(simdi, False)["bloklar"]
    elif wt.is_file():
        for ln in wt.read_text(encoding="utf-8").splitlines()[1:]:
            c = ln.split("\t")
            if len(c) < 7 or c[0] != "tespit" or c[1] != g.isoformat():
                continue
            a = int(c[2][:2]) + int(c[2][3:5]) / 60
            b = int(c[3][:2]) + int(c[3][3:5]) / 60
            if b <= a:
                b = 24.0
            bloklar.append({"a": round(a, 3), "b": round(b, 3), "dk": round(float(c[5]), 1), "tur": c[6] or "odak"})
    zdir = env_yol("CFV_ZIHIN", "/srv/cfv/zihin")
    Z = hakem.zihin_oku(zdir / "gunluk.tsv")
    return _gun_paket(g, bloklar, _kova_gun(Z, g.isoformat()))


def _gun_paket(g: dt.date, bloklar: list[dict], kova: dict | None) -> dict:
    for b in bloklar:
        b["ad"] = TUR_AD.get(b["tur"], b["tur"])
    return {"g": g.isoformat(), "bloklar": sorted(bloklar, key=lambda b: b["a"]), "kova": kova,
            "odak": round(sum(b["dk"] for b in bloklar), 1)}


def _gun_sentetik(g: dt.date) -> dict:
    rng = random.Random(g.toordinal() * 7 + 1)
    bloklar, h = [], rng.uniform(8, 10.5)
    while h < 23:
        uz = rng.uniform(0.45, 1.8)
        if rng.random() < 0.65:
            bloklar.append({"a": round(h, 3), "b": round(min(h + uz, 24), 3), "dk": round(uz * 60 * rng.uniform(.7, 1), 1),
                            "tur": rng.choice(["agent", "agent", "terminal", "iletisim", "web-diger"])})
        h += uz + rng.uniform(0.2, 1.5)
    kova = {k: round(rng.uniform(10, 120), 1) for k, _, _ in ozet.GRUPLAR}
    return _gun_paket(g, bloklar, kova)


# ------------------------------------------------------------------------------------------- ilk veri
def veri(ctx: dict, canli_d: dict, harita_d: dict) -> dict:
    """Sayfaya gömülen JSON (application/json bloğu; çalıştırılmaz)."""
    normal = ozet.normal_gun(ctx)
    bugun = ctx["bugun"]
    kume = {p["g"]: p["c"] for p in harita_d["noktalar"]}
    Z = ctx.get("kova_gunluk") or {}
    gunler = []
    for k in range(max(OYNAT_GUN, len(harita_d["noktalar"])) + 7, 0, -1):
        g = bugun - dt.timedelta(days=k)
        v = ctx["gunler"].get(g.isoformat())
        o = v["odak"] if v else None
        gunler.append({"g": g.isoformat(), "o": None if o is None else round(o, 1), "tip": ozet.gun_tipi(o, normal),
                       "c": kume.get(g.isoformat()), "k": Z.get(g.isoformat())})
    hd = [{"ad": x["ad"], "deger": x["deger"], "taban": x["taban"], "hedef": x["hedef"], "metin": x["metin"],
           "hedef_metin": x["hedef_metin"], "taban_metin": ozet.bicim(x.get("olcu", ""), x["taban"]),
           "durum": ozet.durum_ad(x["durum"], x.get("yon")), "sinif": ozet.durum_sinif(x["durum"], x.get("yon")), "aralik": x.get("aralik")}
          for x in ctx["hedefler"]]
    return {
        "sentetik": ctx["sentetik"], "bugun": bugun.isoformat(), "normal": None if normal is None else round(normal, 1),
        "esik": {"dusuk": ozet.DUSUK, "iyi": ozet.IYI}, "gunler": gunler, "hedefler": hd,
        "gruplar": [{"k": k, "ad": a} for k, a, _ in ozet.GRUPLAR],
        "zaman": {"bu": ctx["kova_bu"], "bu_n": ctx["kova_bu_n"], "onceki": ctx["kova_onceki"],
                  "onceki_n": ctx["kova_onceki_n"]},
        "harita": harita_d, "canli": canli_d,
    }


def gom(v: dict) -> str:
    """<script type="application/json"> içine güvenli gömme ('<' kaçışlı → '</script>' kapanamaz)."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("&", "\\u0026")
