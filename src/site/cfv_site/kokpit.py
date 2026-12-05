"""Bugün ekranı (PLAN §4.1, Faz 1): tek sayı kaynağı. HTML (sayfa) ve /api/kokpit (veri) aynı topla() çıktısından.

    topla(simdi, sentetik, store, canli_d)  → dict (JSON'a hazır; sağlık alanı YOK)
    sayfa(K, nonce)                         → tam HTML (kabuk içinde)
    parcalar(K)                             → yoklamada değişen HTML parçaları (şerit, sıradaki, model, dün)

Gizlilik: yalnız sayı, kategori ve etkinlik SINIFI (Toplantı/Mola/Etkinlik). Pencere başlığı, takvim başlığı,
mesaj ya da prompt metni çıktıya girmez. Uyku/kilo/kalori/öfke bu modülde hiç okunmaz (PLAN kural, satır 31):
ozellikler.tsv'den yalnız tarih, hafta_sonu, yer ve odak_dk sütunları kullanılır.
Sentetik kipte gerçek dosyaların hiçbiri açılmaz.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import random
import re
import statistics
import threading
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site import bicim, oneri

GUN_TIPLERI = ("okul günü", "ev hafta içi", "hafta sonu")
DURUM_AD = {"ustunde": "normalin üstünde", "normalde": "normalde", "altinda": "normalin altında",
            "kayit_yok": "kayıt yok", "baslangic": "başlangıç", "bilinmiyor": "normal henüz yok",
            "kapandi": "gün kapandı"}
KAT_AD = {"gelistirme": "Geliştirme", "agent": "Agent", "terminal": "Terminal", "ai": "AI", "belge": "Belge",
          "cad-3d": "CAD", "planlama": "Planlama", "iletisim": "İletişim", "toplanti": "Toplantı", "video": "Video",
          "sosyal": "Sosyal medya", "oyun": "Oyun", "alisveris": "Alışveriş", "arama": "Arama", "web-bos": "Web",
          "web-diger": "Web", "dosya-gorsel": "Dosyalar", "kayit-uzak": "Uzak masaüstü", "sistem": "Sistem",
          "diger": "Diğer"}
IS = {"gelistirme", "agent", "terminal", "cad-3d", "belge", "ai", "planlama"}
BAND_HAFTA, BAND_MIN_GUN, BAND_YEDEK_GUN = 8, 8, 28
BASLANGIC_SAAT, BASLANGIC_SURE = 11.0, 1.5
VERI_ESKI_DK = 45
EMIN_DEGIL_DK = 240
INSAN_RE = re.compile(r"toplant|meeting|görüşme|gorusme|\bcall\b|zoom|\bmeet\b|sunum|mülakat|ders|lab|sınav|sinav",
                      re.I)
MOLA_RE = re.compile(r"mola|yeme[kğ]|öğle|ogle|kahvalt|lunch|dinner|spor|gym|yürüyüş", re.I)


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def gun_tipi(g: dt.date, yer: str | None) -> str:
    if yer == "okul":
        return "okul günü"
    if g.weekday() >= 5:
        return "hafta sonu"
    return "ev hafta içi"


def yuzdelik(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    a = int(k)
    b = min(a + 1, len(xs) - 1)
    return xs[a] + (xs[b] - xs[a]) * (k - a)


def _at(F: list[float], t: float) -> float:
    from cfv_site.gelecek import at
    return at(F, t)


# ------------------------------------------------------------------------------------------- normal bandı
def bant(gecmis: list[dict], gun: dt.date, tip: str, t: float) -> dict | None:
    """Aynı gün tipinin aynı saatteki P25–P75'i. gecmis: [{"gun": iso, "tip": str, "egri": 25 nokta}, …].
    Son 8 haftada aynı tipten ≥ 8 gün → onlar; yoksa son 28 günün hepsi + az_ornek."""
    sinir = (gun - dt.timedelta(weeks=BAND_HAFTA)).isoformat()
    ayni = [p for p in gecmis if p["tip"] == tip and sinir <= p["gun"] < gun.isoformat()]
    az = len(ayni) < BAND_MIN_GUN
    if az:
        s28 = (gun - dt.timedelta(days=BAND_YEDEK_GUN)).isoformat()
        ayni = [p for p in gecmis if s28 <= p["gun"] < gun.isoformat()]
    if len(ayni) < 3:
        return None
    v = [_at(p["egri"], t) for p in ayni]
    son = [p["egri"][-1] for p in ayni]
    return {"lo": round(yuzdelik(v, .25), 1), "hi": round(yuzdelik(v, .75), 1), "n": len(ayni), "az_ornek": az,
            "tip": tip, "gun_lo": round(yuzdelik(son, .25), 1), "gun_hi": round(yuzdelik(son, .75), 1)}


def durum_sec(odak: float | None, b: dict | None, t: float, ilk: float | None, gecmis_gun: bool = False) -> str:
    if odak is None:
        return "kayit_yok" if (gecmis_gun or t >= BASLANGIC_SAAT) else "baslangic"
    if not gecmis_gun and (t < BASLANGIC_SAAT or ilk is None or t - ilk < BASLANGIC_SURE):
        return "baslangic"
    if b is None:
        return "bilinmiyor"
    if odak > b["hi"]:
        return "ustunde"
    if odak < b["lo"]:
        return "altinda"
    return "normalde"


def kiyas(odak: float | None, b: dict | None, durum: str) -> tuple[str, float | None]:
    """Hero karşılaştırma satırı ve fark (dk). Fark yalnız bant dışında; başlangıçta eksi fark yazılmaz."""
    if b is None:
        return ("Bu gün tipi için henüz yeterli geçmiş yok", None)
    if b["hi"] < 5:
        return ("Bu saatte normalde henüz odak olmaz" + (" · az örnek" if b.get("az_ornek") else ""), None)
    s = f"bu saatte normal {bicim.aralik(b['lo'], b['hi'])}"
    f = None
    if odak is not None:
        if odak > b["hi"]:
            f = odak - b["hi"]
        elif odak < b["lo"] and durum != "baslangic":
            f = odak - b["lo"]
    if f is not None and abs(f) >= 5:
        s += f" · {bicim.sure(abs(f))} {'üstünde' if f > 0 else 'altında'}"
    if b.get("az_ornek"):
        s += " · az örnek"
    return s, (round(f) if f is not None else None)


# ------------------------------------------------------------------------------------------- toplama
def topla(simdi: dt.datetime | None = None, sentetik: bool = True, store=None, canli_d: dict | None = None,
          gun: dt.date | None = None) -> dict:
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    bugun = simdi.date()
    gun = gun or bugun
    if gun > bugun:
        raise ValueError("gelecek gün")
    gecmis_gun = gun < bugun
    t = 24.0 if gecmis_gun else simdi.hour + simdi.minute / 60
    if sentetik:
        H = _ham_sentetik(simdi, gun, t)
    else:
        H = _ham_gercek(simdi, gun, t, store, canli_d)
    return _paket(H, simdi, gun, t, gecmis_gun, sentetik)


def _paket(H: dict, simdi: dt.datetime, gun: dt.date, t: float, gecmis_gun: bool, sentetik: bool) -> dict:
    odak = H["odak"]
    b = bant(H["gecmis"], gun, H["tip"], t) if H["gecmis"] else None
    if gecmis_gun and b:
        b = {**b, "lo": b["gun_lo"], "hi": b["gun_hi"]}
    durum = durum_sec(odak, b, t, H.get("ilk"), gecmis_gun)
    if durum == "baslangic" and odak is not None and odak < 1:
        odak = None                      # sabah "0 dk" yazılmaz: "—"
    satir, f = kiyas(odak, b, durum)
    if gecmis_gun:
        satir = satir.replace("bu saatte normal", "böyle bir günde normal")
    # gün sonu aralığı (model): 5 dk yuvarlak; P10–P90 > 4 sa ise "emin değil"
    gs = H.get("gun_sonu")
    if gs and gs["hi"] - gs["lo"] > EMIN_DEGIL_DK:
        gs = {**gs, "emin_degil": True}
    olcek = max(360.0, (odak or 0) + 30, (gs["hi"] if gs and not gs.get("emin_degil") else 0), (b["hi"] if b else 0))
    olcek = float(60 * -(-olcek // 60))
    son_dk = H.get("son_veri")           # son verinin saati (ondalık)
    veri_eski = (not gecmis_gun and son_dk is not None and (t - son_dk) * 60 > VERI_ESKI_DK and t >= 7)
    uyarilar = []
    if veri_eski:
        uyarilar.append({"tur": "bad", "metin": f"Laptop verisi gelmiyor · son veri {bicim.saat(son_dk)}"})
    etk = H.get("etkinlikler", [])
    oner = None
    if not gecmis_gun:
        oner = oneri.sec(t, etk, H.get("dagitici"), suren=H.get("suren"))
        if veri_eski:
            oner = {"kural": 0, "cumle": f"Son veri {bicim.saat(son_dk)} · laptop kapalı olabilir",
                    "butonlar": [{"ad": "Elle blok başlat", "eylem": "blok", "dk": 25, "birincil": True}]}
    siradaki = []
    if not gecmis_gun:
        for e in sorted((e for e in etk if e["b"] > t), key=lambda e: e["a"])[:3]:
            siradaki.append({"saat": bicim.saat(e["a"]), "ad": e["ad"], "tur": "takvim",
                             "dk": int(round((e["b"] - e["a"]) * 60))})
        for p in oneri.bos_pencereler(t, etk, en_cok=3):
            siradaki.append({"saat": bicim.saat(p["a"]), "ad": "Boş pencere", "tur": "pencere", "dk": p["dk"]})
        siradaki = sorted(siradaki, key=lambda x: x["saat"])[:4]
    kat = H.get("simdi_kat")
    suren = H.get("suren")
    bloklar = H.get("bloklar", [])
    bilgi = _bilgi(bloklar, kat, suren, t, gecmis_gun)
    halka = None
    if gs and gs.get("nokta"):
        halka = round(min(1.0, (odak or 0) / gs["nokta"]), 3)
    K = {
        "g": gun.isoformat(), "tarih": bicim.tarih(gun), "bugun": not gecmis_gun, "sentetik": sentetik,
        "saat": bicim.saat(simdi), "t": round(t, 3), "mod": _mod(t, gecmis_gun),
        "durum": durum, "durum_ad": DURUM_AD[durum],
        "odak": None if odak is None else int(round(odak)), "suren": suren,
        "kiyas": satir, "fark": f, "bant": b, "gun_sonu": gs, "olcek": olcek,
        "simdi_kat": kat, "oneri": oner, "bilgi": bilgi,
        "serit": {"bloklar": bloklar, "aktif": H.get("aktif_saat", []), "yer": H.get("yer", []),
                  "bas": _serit_bas(bloklar), "bit": 24, "son": son_dk, "veri_eski": veri_eski},
        "siradaki": siradaki,
        "model": H.get("model"), "dun": H.get("dun"), "uyarilar": uyarilar,
        "son_veri": bicim.saat(son_dk) if son_dk is not None else None,
        "taze": bool(son_dk is not None and (t - son_dk) * 60 <= 20) if not gecmis_gun else False,
        "halka": halka, "tip": H["tip"],
    }
    K["sekme"] = sekme_basligi(K)
    K["ilk_bos"] = H.get("son_veri") is None and not gecmis_gun
    return K


def _mod(t: float, gecmis: bool) -> str:
    if gecmis:
        return "kapandi"
    if 4 <= t < 10:
        return "sabah"
    if 10 <= t < 19:
        return "gun"
    return "aksam"


def _serit_bas(bloklar: list[dict]) -> int:
    ilk = min((b["a"] for b in bloklar), default=6.0)
    return max(0, min(6, int(ilk)))


def _bilgi(bloklar: list[dict], kat: dict | None, suren: int | None, t: float, gecmis: bool) -> str:
    if not gecmis and kat and suren:
        bas = t - suren / 60
        return f"{bicim.saat(bas)}'ten beri · {kat['ad']} · {bicim.sure(suren)} sürüyor"
    if bloklar:
        b = max(bloklar, key=lambda x: x["b"])
        return f"Son blok {bicim.saat(b['a'])}–{bicim.saat(b['b'])} · {bicim.sure(b['dk'])}"
    return "Henüz odak bloğu yok"


def sekme_basligi(K: dict) -> str:
    if K["bugun"] and K["serit"]["veri_eski"] and K["son_veri"]:
        return f"CFV · son veri {K['son_veri']}"
    if K["odak"] is None:
        return "CFV"
    if K["mod"] == "aksam" or not K["bugun"]:
        return f"{bicim.sure(K['odak'])} · CFV".replace(" dk", "").replace(" sa", " sa")
    if K["fark"] is not None and abs(K["fark"]) >= 5:
        f = ("+" if K["fark"] > 0 else bicim.EKSI) + str(abs(K["fark"]))
        return f"{f} · {K['saat']} · CFV"
    return f"{bicim.sure(K['odak'])} · {K['saat']} · CFV".replace(" ", " ")


# ------------------------------------------------------------------------------------------- gerçek veri
_gecmis_onbellek: dict = {}
_gecmis_kilit = threading.Lock()


def gecmis_gunler(gun: dt.date) -> list[dict]:
    """Son 8 hafta: gün başı saatlik birikimli odak eğrisi + gün tipi. Günde bir kez hesaplanır (dosya mtime'ı)."""
    from cfv import worktrack_analiz as wa
    from cfv_site import gelecek as gl
    oz = gl.tahmin_dir() / "ozellikler.tsv"
    ob = wa.out_dir() / "odak_bloklari.tsv"
    try:
        imza = (gun, oz.stat().st_mtime, ob.stat().st_mtime)
    except OSError:
        return []
    with _gecmis_kilit:
        if _gecmis_onbellek.get("imza") == imza:
            return _gecmis_onbellek["v"]
    tip = {}
    satirlar = []
    for r in gl._tsv(oz):     # yalnız tarih / yer / odak_dk (diğer sütunlara bakılmaz)
        g = r.get("tarih", "")
        od = r.get("odak_dk")
        if not g or not od or od == "nan":
            continue
        tip[g] = gun_tipi(dt.date.fromisoformat(g), r.get("yer"))
        satirlar.append([g, float(od)])
    past = gl.gecmis(satirlar, ob, gun, BAND_HAFTA * 7)
    v = [{"gun": p["gun"], "tip": tip.get(p["gun"], "ev hafta içi"), "egri": p["egri"], "odak": p["odak"]}
         for p in past if p["egri"][-1] > 0 or p["odak"] > 0]
    v += _gecmis_tamamla(v, gun)
    with _gecmis_kilit:
        _gecmis_onbellek.update(imza=imza, v=v)
    return v


def egri_bloklardan(bloklar: list[dict]) -> list[float]:
    """25 nokta (00..24) birikimli odak dk: her blok süresi boyunca düz dağıtılır."""
    e = [0.0] * 25
    for h in range(25):
        top = 0.0
        for b in bloklar:
            if b["b"] <= b["a"]:
                continue
            pay = max(0.0, min(h, b["b"]) - b["a"]) / (b["b"] - b["a"])
            top += b["dk"] * pay
        e[h] = round(top, 1)
    return e


def _gecmis_tamamla(v: list[dict], gun: dt.date) -> list[dict]:
    """ozellikler.tsv günlük üretilir ve birkaç gün geride kalabilir; aradaki günler odak_bloklari.tsv'den
    (aynı kaynak) tamamlanır. Gün tipi yer bilgisi olmadan (okul günü bilinmez → ev/hafta sonu)."""
    from cfv_site import ozet_veri
    son = dt.date.fromisoformat(v[-1]["gun"]) if v else gun - dt.timedelta(days=8)
    out = []
    d = max(son + dt.timedelta(days=1), gun - dt.timedelta(days=7))
    while d < gun:
        try:
            bl = ozet_veri.gun_detay(d, False).get("bloklar", [])
        except Exception:
            bl = []
        if bl:
            e = egri_bloklardan(bl)
            out.append({"gun": d.isoformat(), "tip": gun_tipi(d, None), "egri": e, "odak": e[-1]})
        d += dt.timedelta(days=1)
    return out


def _bugun_yer(gun: dt.date) -> tuple[str | None, tuple[float, float] | None]:
    from cfv_site import gelecek as gl
    p = gl.tahmin_dir() / "donmus" / f"{gun.isoformat()}.json"
    if not p.is_file():
        return None, None
    try:
        T = gl.tahmin_oku(p)
        return T.get("yer"), T.get("misafir")
    except (OSError, ValueError, KeyError):
        return None, None


def takvim_bugun(store, gun: dt.date) -> list[dict]:
    """cfv.sqlite (salt okunur) bugünün saatli takvim etkinlikleri → {a, b, ad=SINIF}. Başlık çıktıya girmez."""
    if store is None:
        return []
    out = []
    try:
        with store.conn() as c:
            rows = c.execute("SELECT title, start_utc, end_utc FROM event WHERE kind='calendar' AND local_date=? "
                             "AND end_utc IS NOT NULL", (gun.isoformat(),)).fetchall()
    except Exception:  # noqa: BLE001  takvim yoksa sayfa yine açılır
        return []
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ)
    for title, s, e in rows:
        try:
            a = (dt.datetime.fromisoformat(s.replace("Z", "+00:00")) - d0).total_seconds() / 3600
            b = (dt.datetime.fromisoformat(e.replace("Z", "+00:00")) - d0).total_seconds() / 3600
        except (ValueError, AttributeError):
            continue
        if b - a >= 20 or b <= a:       # tüm gün / bozuk
            continue
        ad = "Toplantı" if INSAN_RE.search(title or "") else "Mola" if MOLA_RE.search(title or "") else "Etkinlik"
        out.append({"a": round(max(a, 0), 3), "b": round(min(b, 24), 3), "ad": ad})
    return sorted(out, key=lambda x: x["a"])


def _canli_pencere(simdi: dt.datetime, t: float) -> dict:
    """current.json + activity kuyruğu: şu anki kategori, süren iş serisi, son 20 dk dağınıklık. Yalnız kategori."""
    from cfv import odak_uyari as ou
    from cfv import worktrack_analiz as wa
    from cfv.sources import worktrack as wt
    out = {"simdi_kat": None, "suren": None, "dagitici": None, "son_veri": None}
    src = ou.SRC
    try:
        rows = ou.read_tail(src / "activity.jsonl", 1 << 20)
    except OSError:
        return out
    rows = ou.acik_pencere(rows, src / "current.json")
    if not rows:
        return out
    cat = wa.Kategorici(wa.load_extra())
    now = simdi.timestamp()
    t1 = max(wt.row_span(r)[1] for r in rows)
    d0 = dt.datetime.combine(simdi.date(), dt.time(), DEFAULT_TZ).timestamp()
    out["son_veri"] = round(min((t1 - d0) / 3600, t), 3) if t1 > d0 else None
    if now - t1 > 3 * 60:
        return out      # açık pencere bilinmiyor (laptop uykuda / veri gecikti)
    son = max(rows, key=lambda r: wt.row_span(r)[1])
    k = cat(son.get("class"), son.get("title"))
    out["simdi_kat"] = {"kod": k, "ad": KAT_AD.get(k, "Diğer")}
    # süren iş serisi (≤ 2 dk boşluk); 25 dk'yı geçince odak bloğuna girer → gösterilmez
    w = sorted(((s, e, cat(r.get("class"), r.get("title"))) for s, e, r in ou.pencere(rows, t1 - 3600, t1 + 1)),
               key=lambda x: x[0])
    bas, imlec = None, t1
    for s, e, kk in reversed(w):
        if e < imlec - 120:
            break
        if kk in wa.DAGITICI:
            break
        if kk in IS:
            bas = s
        imlec = min(imlec, s)
    if bas is not None:
        dk = int((t1 - bas) // 60)
        if 1 <= dk < 25:
            out["suren"] = dk
    # son 20 dk: dakika başı sınıf (odak / dağınık / boş)
    dak = []
    for i in range(20):
        m = t1 - (20 - i) * 60 + 30
        kk = next((c for s, e, c in w if s <= m < e), None)
        dak.append("d" if kk in wa.DAGITICI else "o" if kk in IS else "b" if kk is None else "n")
    m = ou.olc(rows, t1, cat, None)
    neden = ou.nedenler(m)
    out["dagitici"] = {"acik": bool({"dagilma", "zapping"} & set(neden)), "daginik": dak.count("d"),
                       "odak": dak.count("o"), "dakikalar": "".join(dak)}
    return out


def _ham_gercek(simdi: dt.datetime, gun: dt.date, t: float, store, canli_d: dict | None) -> dict:
    from cfv_site import ozet_veri
    gecmis = gecmis_gunler(min(gun + dt.timedelta(days=1), simdi.date()) if gun < simdi.date() else gun)
    if gun < simdi.date():
        return _gecmis_gun_ham(gun, gecmis, simdi, store)
    cn = canli_d or ozet_veri.canli(simdi, False)
    yer, misafir = _bugun_yer(gun)
    H = {"gecmis": gecmis, "tip": gun_tipi(gun, yer), "bloklar": _bloklar(cn.get("bloklar", []))}
    son = cn.get("son")
    H["odak"] = sum(x["dk"] for x in H["bloklar"]) if son is not None else None   # büyük sayı = şeritteki bloklar
    H["ilk"] = min((b["a"] for b in H["bloklar"]), default=None)
    if H["ilk"] is None and son is not None:
        H["ilk"] = _ilk_aktif(cn)
    H.update(_canli_pencere(simdi, t))
    if H["son_veri"] is None:
        H["son_veri"] = son
    H["etkinlikler"] = takvim_bugun(store, gun)
    H["yer"] = _yer_serit(yer, misafir)
    H["gun_sonu"] = _gun_sonu(cn)
    H["model"] = _model(cn, H["gun_sonu"])
    H["dun"] = _dun(gun, gecmis, False)
    return H


def _ilk_aktif(cn: dict) -> float | None:
    g = cn.get("gercek") or []
    for i, v in enumerate(g):
        if v and v > 0:
            return i / 4
    return None


def _bloklar(bl: list[dict]) -> list[dict]:
    return [{"a": b["a"], "b": b["b"], "dk": int(round(b["dk"])), "tur": b.get("tur", "odak")} for b in bl
            if b["b"] > b["a"]]


def _yer_serit(yer: str | None, misafir) -> list[dict]:
    if not yer:
        return []
    ad = {"ev": "ev", "okul": "okul", "disari": "dışarı"}.get(yer, yer)
    out = [{"a": 6.0, "b": 24.0, "ad": ad, "tur": "yer"}]
    if misafir:
        a, b = misafir
        out.append({"a": a, "b": b, "ad": "askıda", "tur": "askida"})
    return out


def _gun_sonu(cn: dict) -> dict | None:
    ta = cn.get("tahmin")
    if not ta:
        return None
    nokta = ta["nokta"]
    lo, hi = (ta["lo"][-1] or nokta * .75), (ta["hi"][-1] or nokta * 1.25)
    gu = cn.get("guncel") or []
    if gu:
        yeni = gu[-1]["tahmin"]
        oran = yeni / nokta if nokta else 1
        nokta, lo, hi = yeni, lo * oran, hi * oran
    return {"nokta": bicim.yuvarla5(nokta), "lo": bicim.yuvarla5(lo), "hi": bicim.yuvarla5(hi),
            "guncel": gu[-1]["saat"] if gu else None}


def _model(cn: dict, gs: dict | None) -> dict | None:
    ta = cn.get("tahmin")
    if not ta or not gs:
        return None
    return {"cumle": f"Model gün sonu {bicim.tahmin(gs['nokta'])} görüyor",
            "not": (f"100'de 80 ihtimalle {bicim.aralik(gs['lo'], gs['hi'])}" if not gs.get("emin_degil")
                    else "Model bugün emin değil"),
            "gercek": cn.get("gercek"), "egri": ta.get("egri"), "lo": ta.get("lo"), "hi": ta.get("hi"),
            "normal": cn.get("normal"), "t": cn.get("t"), "ad": ta.get("ad")}


def _dun(gun: dt.date, gecmis: list[dict], sentetik: bool) -> dict | None:
    dun = (gun - dt.timedelta(days=1)).isoformat()
    p = next((x for x in gecmis if x["gun"] == dun), None)
    if not p:
        return None
    b = bant(gecmis, gun - dt.timedelta(days=1), p["tip"], 24.0)
    od = p["odak"]
    if b:
        d = "ustunde" if od > b["gun_hi"] else "altinda" if od < b["gun_lo"] else "normalde"
    else:
        d = "bilinmiyor"
    saatlik = [round(p["egri"][h + 1] - p["egri"][h], 1) for h in range(24)]
    return {"g": dun, "odak": int(round(od)), "durum": d, "durum_ad": DURUM_AD[d], "saatlik": saatlik}


def _gecmis_gun_ham(gun: dt.date, gecmis: list[dict], simdi: dt.datetime, store) -> dict:
    from cfv_site import ozet_veri
    p = next((x for x in gecmis if x["gun"] == gun.isoformat()), None)
    det = ozet_veri.gun_detay(gun, False, simdi=simdi)     # ozellikler.tsv geride kalsa da bloklar vardır
    bl = _bloklar(det.get("bloklar", []))
    od = sum(x["dk"] for x in bl) if bl else (p["odak"] if p else None)     # büyük sayı = şeritteki bloklar
    return {"gecmis": gecmis, "tip": p["tip"] if p else gun_tipi(gun, None),
            "odak": od, "bloklar": bl, "ilk": None,
            "son_veri": None, "etkinlikler": [], "yer": [], "gun_sonu": None, "model": None,
            "dun": _dun(gun, gecmis, False)}


# ------------------------------------------------------------------------------------------- sentetik
def _gecmis_sentetik(gun: dt.date) -> list[dict]:
    from cfv_site.ozet_veri import _profil_sentetik
    F = _profil_sentetik()
    out = []
    for k in range(1, BAND_HAFTA * 7 + 1):
        g = gun - dt.timedelta(days=k)
        rng = random.Random(g.toordinal() * 13 + 5)
        tip = "hafta sonu" if g.weekday() >= 5 else ("okul günü" if g.weekday() in (1, 3) else "ev hafta içi")
        top = {"okul günü": 120, "ev hafta içi": 220, "hafta sonu": 170}[tip] * rng.uniform(.6, 1.4)
        egri = [round(top * F[min(h * 4, 96)], 1) for h in range(25)]
        out.append({"gun": g.isoformat(), "tip": tip, "egri": egri, "odak": round(top, 1)})
    return sorted(out, key=lambda x: x["gun"])


def _ham_sentetik(simdi: dt.datetime, gun: dt.date, t: float) -> dict:
    from cfv_site import ozet_veri
    gecmis = _gecmis_sentetik(gun)
    tip = "hafta sonu" if gun.weekday() >= 5 else ("okul günü" if gun.weekday() in (1, 3) else "ev hafta içi")
    if gun < simdi.date():
        det = ozet_veri._gun_sentetik(gun)
        bl = _bloklar(det["bloklar"])
        return {"gecmis": gecmis, "tip": tip, "odak": sum(x["dk"] for x in bl), "bloklar": bl,
                "ilk": None, "son_veri": None, "etkinlikler": [], "yer": [], "gun_sonu": None, "model": None,
                "dun": _dun(gun, gecmis, True)}
    cn = ozet_veri.canli(simdi, True)
    rng = random.Random(gun.toordinal() * 31 + simdi.hour)
    son = cn.get("son")
    bl = _bloklar(cn.get("bloklar", []))
    H = {"gecmis": gecmis, "tip": tip, "bloklar": bl, "odak": sum(x["dk"] for x in bl) if son is not None else None,
         "ilk": 8.6 if son is not None else None, "son_veri": round(t - 2 / 60, 3) if son is not None else None}
    if son is not None and 8 <= t < 23.5:
        # tek sınıflandırma: dakika kareleri → çip (son dakika) ve süren seri (sondaki iş dakikaları)
        daginik = simdi.hour % 3 == 2
        k = "video" if daginik else rng.choice(["gelistirme", "agent", "agent", "terminal", "belge"])
        H["simdi_kat"] = {"kod": k, "ad": KAT_AD[k]}
        son_blok = max((b["b"] for b in bl), default=None)
        if daginik:
            dk = "".join(rng.choice("dddddn") for _ in range(19)) + "d"
            H["suren"] = None
        elif son_blok is not None and t - son_blok < 2 / 60:
            dk = "o" * 20                         # süren blok zaten 25 dk'yı geçmiş: şeritte blok olarak çizili
            H["suren"] = None
        else:
            s = rng.randint(3, 22)
            if son_blok is not None:
                s = max(1, min(s, int((t - son_blok) * 60) - 2))
            dk = "o" * 20 if s >= 20 else "".join(rng.choice("oobn") for _ in range(20 - s - 1)) + "b" + "o" * s
            H["suren"] = s
        H["dagitici"] = {"acik": daginik, "daginik": dk.count("d"), "odak": dk.count("o"), "dakikalar": dk}
    H["etkinlikler"] = [{"a": 15.75, "b": 16.75, "ad": "Toplantı"}, {"a": 19.0, "b": 19.75, "ad": "Mola"}]
    H["yer"] = _yer_serit("okul" if tip == "okul günü" else "ev", (12.0, 13.0) if tip == "hafta sonu" else None)
    H["gun_sonu"] = _gun_sonu(cn)
    H["model"] = _model(cn, H["gun_sonu"])
    H["dun"] = _dun(gun, gecmis, True)
    return H


# ------------------------------------------------------------------------------------------- HTML
def _nokta(durum: str) -> str:
    return f'<i class="nokta n-{durum}" aria-hidden="true"></i>'


def hero_sayi(K: dict) -> str:
    if K["odak"] is None:
        return '<span class="sayi-bos">—</span>'
    n = K["odak"]
    sa, dk = divmod(n, 60)
    if sa:
        return (f'<span class="nf" data-v="{sa}">{sa}</span><span class="birim">sa</span> '
                f'<span class="nf" data-v="{dk}">{dk}</span><span class="birim">dk</span>')
    return f'<span class="nf" data-v="{dk}">{dk}</span><span class="birim">dk</span>'


def _yuzde(x: float, olcek: float) -> str:
    return f"{max(0.0, min(100.0, 100 * x / olcek)):.2f}%"


def bullet(K: dict) -> str:
    o = K["olcek"]
    b, gs = K["bant"], K["gun_sonu"]
    parca = ['<div class="bullet-iz">']
    if b:
        parca.append(f'<span class="bullet-bant" style="--x:{_yuzde(b["lo"], o)};--w:{_yuzde(b["hi"] - b["lo"], o)}"></span>')
    if gs and not gs.get("emin_degil") and K["bugun"]:
        parca.append(f'<span class="bullet-aralik" style="--x:{_yuzde(gs["lo"], o)};--w:{_yuzde(gs["hi"] - gs["lo"], o)}"></span>')
    parca.append(f'<span class="bullet-dolgu" style="--s:{(K["odak"] or 0) / o:.4f}"></span></div>')
    b_et = b if b and b["hi"] >= 5 else None      # normal ≈ 0 → etiket yok (kıyas cümlesi söyler)
    orta = 100 * (b_et["lo"] + b_et["hi"]) / 2 / o if b_et else 50
    et = ['<div class="bullet-et">' + ('<span>0</span>' if orta >= 8 else '')]
    if b_et:
        b = b_et
        et.append(f'<span class="et-normal{" kenar-sol" if orta < 8 else " kenar-sag" if orta > 92 else ""}" style="--x:{_yuzde((b["lo"] + b["hi"]) / 2, o)}">normal</span>')
    if gs and not gs.get("emin_degil") and K["bugun"]:
        et.append(f'<span class="et-gunsonu" style="--x:{_yuzde((gs["lo"] + gs["hi"]) / 2, o)}">gün sonu '
                  f'{_e(bicim.tahmin(gs["nokta"]))}</span>')
    et.append(f'<span class="et-son">{int(o // 60)} sa</span></div>')
    return "".join(parca) + "".join(et)


def oneri_html(K: dict) -> str:
    o = K["oneri"]
    if not o:
        return ""
    ek = ""
    if o.get("dakikalar"):
        kutu = "".join(f'<i class="dk dk-{c}"></i>' for c in o["dakikalar"])
        d = o["dakikalar"]
        ek = (f'<div class="dakikalar" aria-hidden="true">{kutu}</div><div class="dakika-et"><span>'
              f'{d.count("d")} dk dağınık</span><span>{d.count("o")} dk odak</span></div>')
    btn = "".join(
        f'<button type="button" class="dugme{" birincil" if x.get("birincil") else ""}" data-eylem="{_e(x["eylem"])}"'
        f' data-dk="{int(x.get("dk", 25))}">{_e(x["ad"])}</button>' for x in o["butonlar"])
    return (f'<p class="etiket">Öneri</p><p class="oneri-cumle">{_e(o["cumle"])}</p>{ek}'
            f'<div class="dugmeler">{btn}</div><p class="oneri-durum" role="status" hidden></p>')


def serit(K: dict) -> str:
    S = K["serit"]
    a0, a1 = S["bas"], S["bit"]
    w = a1 - a0

    def x(h):
        return f"{max(0.0, min(100.0, 100 * (h - a0) / w)):.2f}%"

    def gen(a, b):
        return f"{max(0.0, min(100.0, 100 * (b - a) / w)):.2f}%"

    t = K["t"] if K["bugun"] else 24.0
    sen = []
    for h, v in enumerate(S.get("aktif") or []):
        if v >= 5 and h + 1 > a0:
            sen.append(f'<span class="s-aktif" style="left:{x(max(h, a0))};width:{gen(max(h, a0), h + 1)}"></span>')
    for b in S["bloklar"]:
        sen.append(f'<span class="s-blok s-{_e(b.get("tur", "odak"))}" style="left:{x(b["a"])};width:{gen(b["a"], b["b"])}"'
                   f' data-bilgi="{_e(bicim.saat(b["a"]) + "–" + bicim.saat(b["b"]) + " · odak · " + bicim.sure(b["dk"]))}"></span>')
    if K["bugun"] and K.get("suren"):
        a = max(a0, t - K["suren"] / 60)
        ad = (K.get("simdi_kat") or {}).get("ad", "iş")
        sen.append(f'<span class="s-suren" style="left:{x(a)};width:{gen(a, t)}" title="sürüyor, henüz sayılmadı"'
                   f' data-bilgi="{_e(bicim.saat(a) + "’ten beri · " + ad + " · " + str(K["suren"]) + " dk sürüyor (25 dk’da sayılır)")}"></span>')
    if S.get("veri_eski") and S.get("son") is not None:
        sen.append(f'<span class="s-eski" style="left:{x(S["son"])};width:{gen(S["son"], t)}"></span>')
    gelecek = []
    if K["bugun"]:
        for s in K["siradaki"]:
            hh, mm = s["saat"].split(":")
            a = int(hh) + int(mm) / 60
            gelecek.append(f'<span class="s-gelecek s-{_e(s["tur"])}" style="left:{x(a)};width:{gen(a, a + s["dk"] / 60)}">'
                           f'<em>{_e(s["ad"].lower() if s["tur"] == "pencere" else s["ad"])}</em></span>')
    yer = "".join(f'<span class="y-{_e(y["tur"])}" style="left:{x(y["a"])};width:{gen(max(y["a"], a0), min(y["b"], t))}">'
                  f'<em>{_e(y["ad"])}</em></span>' for y in S.get("yer") or [] if min(y["b"], t) > max(y["a"], a0))
    eksen = "".join(f'<span style="left:{x(h)}">{h:02d}</span>' for h in range(a0 + (a0 % 3 and 3 - a0 % 3), a1 + 1, 3))
    simdi = (f'<span class="s-simdi" style="left:{x(t)}"><b>{_e(K["saat"])}</b></span>' if K["bugun"] else "")
    dolu = x(t)
    return (f'<div class="serit" style="--dolu:{dolu}" data-bas="{a0}" data-bit="{a1}">'
            f'<span class="serit-ad ad-sen">sen</span><span class="serit-ad ad-yer">yer</span>'
            f'<div class="serit-alan"><div class="serit-sen"><div class="serit-gecmis">{"".join(sen)}</div>'
            f'{"".join(gelecek)}</div><div class="serit-yer">{yer}</div>{simdi}'
            f'<div class="serit-eksen">{eksen}</div></div></div>')


def siradaki_html(K: dict) -> str:
    if not K["bugun"]:
        return ""
    if not K["siradaki"]:
        return '<p class="etiket">Sıradaki</p><p class="sessiz">Bugün için sırada bir şey yok.</p>'
    li = "".join(f'<li><span class="s-saat">{_e(s["saat"])}</span><i class="kare k-{_e(s["tur"])}"></i>'
                 f'<span class="s-ad">{_e(s["ad"])}{" <small>takvim</small>" if s["tur"] == "takvim" else ""}</span>'
                 f'<span class="s-dk">{_e(bicim.sure(s["dk"]))}</span></li>' for s in K["siradaki"])
    return f'<p class="etiket">Sıradaki</p><ul class="liste">{li}</ul>'


def model_svg(M: dict, W: int = 400, H: int = 110, eksen: bool = False) -> str:
    """Birikimli: gerçek (2 px accent), model (1,5 px kesik), model aralığı (açık accent bant), normal (gri)."""
    seri = [v for k in ("gercek", "egri", "hi", "normal") for v in (M.get(k) or []) if v is not None]
    ust = max(seri + [60]) * 1.08
    a0, a1 = 6.0, 24.0

    def X(i):
        return (i / 4 - a0) / (a1 - a0) * W

    def Y(v):
        return H - v / ust * H

    def yol(arr, sadece=None):
        p = []
        for i, v in enumerate(arr or []):
            if v is None or i / 4 < a0:
                continue
            p.append(f"{'M' if not p else 'L'}{X(i):.1f},{Y(v):.1f}")
        return " ".join(p)

    parca = [f'<svg class="model-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="none" role="img" '
             f'aria-label="{_e(M["cumle"])}">']
    if M.get("lo") and M.get("hi"):
        lo = [(X(i), Y(v)) for i, v in enumerate(M["lo"]) if v is not None and i / 4 >= a0]
        hi = [(X(i), Y(v)) for i, v in enumerate(M["hi"]) if v is not None and i / 4 >= a0]
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in hi) + " L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in reversed(lo)) + "Z"
        parca.append(f'<path class="m-aralik" d="{d}"/>')
    if M.get("normal"):
        parca.append(f'<path class="m-normal" d="{yol(M["normal"])}"/>')
    if M.get("egri"):
        parca.append(f'<path class="m-model" d="{yol(M["egri"])}"/>')
    if M.get("gercek"):
        parca.append(f'<path class="m-gercek" d="{yol(M["gercek"])}"/>')
        son = [(i, v) for i, v in enumerate(M["gercek"]) if v is not None and i / 4 >= a0]
        if son:
            i, v = son[-1]
            parca.append(f'<circle class="m-son" cx="{X(i):.1f}" cy="{Y(v):.1f}" r="3.5"/>')
    parca.append("</svg>")
    return "".join(parca)


def model_html(K: dict) -> str:
    M = K.get("model")
    if not M:
        return ""
    return (f'<div class="kart-bas"><p class="etiket">Model vs Ben</p>'
            f'<button type="button" class="bag" data-ac="sayfa-model">Ayrıntı <svg viewBox="0 0 16 16" '
            f'aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg></button></div>'
            f'<p class="kart-cumle">{_e(M["cumle"])}</p>'
            f'<div class="model-cizim">{model_svg(M)}<span class="m-et">normal</span></div>'
            f'<p class="not">{_e(M["not"])}</p>')


def dun_html(K: dict) -> str:
    sat = []
    d = K.get("dun")
    if d:
        mx = max(d["saatlik"] + [1])
        mini = "".join(f'<i style="--h:{v / mx:.2f}"></i>' for v in d["saatlik"][6:])
        sat.append(f'<li><a href="/gun/{_e(d["g"])}" class="satir"><svg class="ik" viewBox="0 0 16 16" aria-hidden="true">'
                   f'<path d="M10 3L5 8l5 5"/></svg><span>{"Dün" if K["bugun"] else _e(bicim.tarih(dt.date.fromisoformat(d["g"])))} <b>{_e(bicim.sure(d["odak"]))}</b> · {_e(d["durum_ad"])}</span>'
                   f'<span class="mini" aria-hidden="true">{mini}</span><svg class="ok" viewBox="0 0 16 16" aria-hidden="true">'
                   f'<path d="M6 3l5 5-5 5"/></svg></a></li>')
    for u in K.get("uyarilar", []):
        sat.append(f'<li><a href="/kesif" class="satir uyari"><svg class="ik" viewBox="0 0 16 16" aria-hidden="true">'
                   f'<path d="M8 2l6.5 11.5h-13z M8 6.5v3.5 M8 11.8v.2"/></svg><span>{_e(u["metin"])}</span>'
                   f'<svg class="ok" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg></a></li>')
    if not sat:
        return ""
    return f'<p class="etiket">{"Dün" if K["bugun"] else "Önceki gün"}</p><ul class="liste">{"".join(sat)}</ul>'


def parcalar(K: dict) -> dict:
    return {"bullet": bullet(K), "oneri": oneri_html(K), "serit": serit(K), "siradaki": siradaki_html(K),
            "model": model_html(K), "dun": dun_html(K)}


def api(K: dict) -> dict:
    """/api/kokpit gövdesi: sayılar + HTML parçaları. Model eğrileri parçada (SVG) olduğu için ham dizi gitmez."""
    v = {k: K[k] for k in ("g", "tarih", "bugun", "saat", "mod", "durum", "durum_ad", "odak", "suren", "kiyas",
                           "fark", "simdi_kat", "bilgi", "son_veri", "taze", "halka", "sekme", "sentetik")}
    return {"v": v, "parca": parcalar(K)}


def _ust_hero(K: dict) -> str:
    kat = K.get("simdi_kat")
    cip = (f'<span class="cip" id="simdi-cip">şu an: {_e(kat["ad"])}</span>' if kat and K["bugun"]
           else '<span class="cip" id="simdi-cip" hidden></span>')
    suren = (f'<span class="suren" id="suren"><i></i>+{K["suren"]} dk sürüyor</span>' if K.get("suren")
             else '<span class="suren" id="suren" hidden></span>')
    ilk_not = ('<p class="ilk-not">İlk laptop verisi ~15 dk içinde gelir.</p>' if K.get("ilk_bos") else "")
    return (f'<div class="durum" id="durum">{_nokta(K["durum"])}<span id="durum-ad">{_e(K["durum_ad"])}</span>'
            f'{cip}</div>'
            f'<button type="button" class="sayi" id="sayi" data-ac="sayfa-dakika" aria-label="Bugünün dakikaları">'
            f'<span class="sayi-ic" id="sayi-ic">{hero_sayi(K)}</span>{suren}</button>'
            f'<p class="kiyas" id="kiyas">{_e(K["kiyas"])}</p>{ilk_not}'
            f'<div class="bullet" id="p-bullet">{bullet(K)}</div>')


def _dakika_sayfa(K: dict) -> str:
    li = "".join(f'<li><span class="s-saat">{_e(bicim.saat(b["a"]))}–{_e(bicim.saat(b["b"]))}</span>'
                 f'<span class="s-ad">odak bloğu</span><span class="s-dk">{_e(bicim.sure(b["dk"]))}</span></li>'
                 for b in sorted(K["serit"]["bloklar"], key=lambda b: b["a"]))
    top = sum(b["dk"] for b in K["serit"]["bloklar"])
    return (f'<dialog class="alt-sayfa" id="sayfa-dakika" aria-labelledby="sd-b"><div class="tutamak"></div>'
            f'<form method="dialog"><button class="kapat" aria-label="Kapat">×</button></form>'
            f'<h2 id="sd-b">{"Bugünün" if K["bugun"] else "Günün"} dakikaları</h2>'
            f'<p class="kart-cumle">{len(K["serit"]["bloklar"])} odak bloğu · {_e(bicim.sure(top))}</p>'
            f'<ul class="liste">{li or "<li class=sessiz>Henüz blok yok</li>"}</ul>'
            f'<p class="not">Odak bloğu: en az 25 dk, aradaki boşluk en çok 2 dk, dağıtıcı payı %10’dan az. '
            f'Pencere başlığı gösterilmez.</p></dialog>')


def _model_sayfa(K: dict) -> str:
    M = K.get("model")
    if not M:
        return ""
    return (f'<dialog class="alt-sayfa" id="sayfa-model" aria-labelledby="sm-b"><div class="tutamak"></div>'
            f'<form method="dialog"><button class="kapat" aria-label="Kapat">×</button></form>'
            f'<h2 id="sm-b">Model vs Ben</h2><p class="kart-cumle">{_e(M["cumle"])}</p>'
            f'<div class="model-cizim buyuk">{model_svg(M, 800, 260)}</div>'
            f'<div class="model-eksen">{"".join(f"<span>{h:02d}</span>" for h in range(6, 25, 3))}</div>'
            f'<p class="not">Düz mavi: bugün gerçekleşen birikimli odak. Kesik: modelin beklediği gidiş '
            f'({_e(M.get("ad") or "model")}). Açık mavi: modelin aralığı. Gri: normal gün. {_e(M["not"])}.</p>'
            f'<p><a class="bag" href="/ayrinti/bugun-model-vs-ben.html">Tam karşılaştırma</a></p></dialog>')


def sayfa(K: dict, nonce: str, etag: str = "") -> str:
    from cfv_site import kabuk
    gov = (f'<main class="bugun mod-{_e(K["mod"])}" id="bugun" data-g="{_e(K["g"])}" data-bugun="{int(K["bugun"])}" '
           f'data-halka="{K["halka"] if K["halka"] is not None else ""}" data-taze="{int(K["taze"])}" data-etag="{_e(etag)}">'
           f'<section class="hero"><div class="hero-sol">{_ust_hero(K)}</div>'
           f'<div class="hero-sag kart" id="p-oneri"{"" if K["bugun"] else " hidden"}>{oneri_html(K)}</div></section>'
           f'<section class="gun-serit"><div class="bilgi-satir"><span id="bilgi">{_e(K["bilgi"])}</span>'
           f'<span class="ipucu">bloğa dokun · ikinci dokunuş ayrıntı</span></div>'
           f'<div id="p-serit">{serit(K)}</div></section>'
           f'<section class="ikili"{"" if K["bugun"] else " hidden"}><div id="p-siradaki">{siradaki_html(K)}</div><div id="p-model">{model_html(K)}</div></section>'
           f'<section class="dun" id="p-dun">{dun_html(K)}</section>'
           f'<footer class="alt-not"><details><summary>Nasıl okunur</summary><p>Büyük sayı bugünkü odak dakikası '
           f'(25 dk ve üstü bloklar). “Normal”, aynı gün tipinin ({_e(K["tip"])}) aynı saatteki orta yarısıdır '
           f'(son 8 haftanın P25–P75’i). Gri bant normal, mavi dolgu sen, köşeli alan modelin gün sonu aralığı.</p>'
           f'</details>{"<span class=cip>Örnek veri</span>" if K["sentetik"] else ""}</footer>'
           f'{_dakika_sayfa(K)}{_model_sayfa(K)}</main>')
    return kabuk.sayfa(
        baslik=K["sekme"], govde=gov, sekme="bugun", gun=K["g"], bugun_mu=K["bugun"],
        tazelik=K["son_veri"], taze=K["taze"], css=("kokpit.css",), js=("kokpit.js",), nonce=nonce,
        sentetik=K["sentetik"])


def simdi(simdi_: dt.datetime | None = None, sentetik: bool = True) -> dict:
    """/api/simdi (30 sn): şu anki kategori + süren seri. Yalnız kategori adı; başlık yok."""
    simdi_ = simdi_ or dt.datetime.now(DEFAULT_TZ)
    t = simdi_.hour + simdi_.minute / 60
    if sentetik:
        H = _ham_sentetik(simdi_, simdi_.date(), t)
        return {"simdi_kat": H.get("simdi_kat"), "suren": H.get("suren")}
    P = _canli_pencere(simdi_, t)
    return {"simdi_kat": P["simdi_kat"], "suren": P["suren"]}
