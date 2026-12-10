"""Bugün ekranı (PLAN §4.1, Faz 1): tek sayı kaynağı. HTML (sayfa) ve /api/kokpit (veri) aynı topla() çıktısından.

    topla(simdi, sentetik, store, canli_d)  → dict (JSON'a hazır; sağlık alanı YOK)
    sayfa(K, nonce)                         → tam HTML (kabuk içinde)
    parcalar(K)                             → yoklamada değişen HTML parçaları (bullet, öneri, şerit, sonra, tablo)

Gizlilik: yalnız sayı, kategori ve etkinlik SINIFI (Toplantı/Mola/Etkinlik). Pencere başlığı, takvim başlığı,
mesaj ya da prompt metni çıktıya girmez. Uyku/kilo/kalori/öfke bu modülde hiç okunmaz (PLAN kural, satır 31):
ozellikler.tsv'den yalnız tarih, hafta_sonu, yer ve odak_dk sütunları kullanılır.
Sentetik kipte gerçek dosyaların hiçbiri açılmaz.
"""

from __future__ import annotations

import datetime as dt
import math
import html
import json
import os
import random
import re
import statistics
import threading
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site import ayarlar, bicim, gunritmi, kayit, oneri, pencere

GUN_TIPLERI = ("okul günü", "ev hafta içi", "hafta sonu")
DURUM_AD = {"ustunde": "normalin üstünde", "normalde": "normalde", "altinda": "normalin altında",
            "kayit_yok": "kayıt yok", "baslangic": "başlangıç", "bilinmiyor": "normal henüz yok",
            "kapandi": "gün kapandı", "askida": "askıda", "gunaydin": "günaydın", "kapaniyor": "gün kapanıyor"}
ELLE_AD = {"odak": "Odak", "ders": "Ders", "uretim": "Üretim", "operasyon": "Operasyon", "ogrenme": "Öğrenme",
           "diger": "Diğer"}
PLAN_KOD = {"Ders": "ders", "Üretim": "uretim", "Operasyon": "operasyon", "Öğrenme": "ogrenme", "Diğer": "diger"}
KAT_AD = {"gelistirme": "Geliştirme", "agent": "Agent", "terminal": "Terminal", "ai": "AI", "belge": "Belge",
          "cad-3d": "CAD", "planlama": "Planlama", "iletisim": "İletişim", "toplanti": "Toplantı", "video": "Video", "video-ders": "Ders videosu",
          "sosyal": "Sosyal medya", "oyun": "Oyun", "alisveris": "Alışveriş", "arama": "Arama", "web-bos": "Web",
          "web-diger": "Web", "dosya-gorsel": "Dosyalar", "kayit-uzak": "Uzak masaüstü", "sistem": "Sistem",
          "diger": "Diğer"}
IS = {"gelistirme", "agent", "terminal", "cad-3d", "belge", "ai", "planlama", "video-ders"}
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
    # alt sınır sıfıra yuvarlanıyorsa "0 dk – 10 dk" değil "en çok 10 dk" (sabah "0 dk" çıkmaz, PLAN Faz 1)
    s = (f"bu saatte normal en çok {bicim.sure(b['hi'])}" if b["lo"] < 5
         else f"bu saatte normal {bicim.aralik(b['lo'], b['hi'])}")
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
    D = kayit.durum(gun, sentetik, simdi.timestamp())
    sayilir = tuple(D["sayilir"]) if not gecmis_gun else ()
    if sentetik:
        H = _ham_sentetik(simdi, gun, t)
    else:
        H = _ham_gercek(simdi, gun, t, store, canli_d, sayilir)
    return _paket(H, simdi, gun, t, gecmis_gun, sentetik, D, kayit.plan(gun, sentetik))


def _paket(H: dict, simdi: dt.datetime, gun: dt.date, t: float, gecmis_gun: bool, sentetik: bool,
           D: dict | None = None, plan: list[dict] | None = None) -> dict:
    D = D or kayit.durum(gun, sentetik, simdi.timestamp())
    now = simdi.timestamp()
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp()
    odak = H["odak"]
    # askıdaki günler (misafir/hasta) normale girmez
    askida_g = kayit.askida_gunler([p["gun"] for p in H["gecmis"]], sentetik) if H["gecmis"] else set()
    gecmis = [p for p in H["gecmis"] if p["gun"] not in askida_g]
    b = bant(gecmis, gun, H["tip"], t) if gecmis else None
    if gecmis_gun and b:
        b = {**b, "lo": b["gun_lo"], "hi": b["gun_hi"]}
    durum = durum_sec(odak, b, t, H.get("ilk"), gecmis_gun)
    if durum == "baslangic" and odak is not None and odak < 1:
        odak = None                      # sabah "0 dk" yazılmaz: "—"
    satir, f = kiyas(odak, b, durum)
    if gecmis_gun:
        satir = satir.replace("bu saatte normal", "böyle bir günde normal")
    if D["askida"]:
        durum, f = "askida", None
        satir = "Askıdaki gün · normale, deneylere ve modele girmez"
    # gün sonu aralığı (model): 5 dk yuvarlak; P10–P90 > 4 sa ise "emin değil"
    gs = H.get("gun_sonu")
    M = H.get("model")
    if gs and M and not gecmis_gun and odak is not None:
        gs, M = _capa(gs, M, odak, t)
    if gs and gs["hi"] - gs["lo"] > EMIN_DEGIL_DK:
        gs = {**gs, "emin_degil": True}
    olcek = max(360.0, (odak or 0) + 30, (gs["hi"] if gs and not gs.get("emin_degil") else 0), (b["hi"] if b else 0))
    olcek = float(60 * -(-olcek // 60))
    son_dk = H.get("son_veri")           # son verinin saati (ondalık)
    veri_eski = (not gecmis_gun and son_dk is not None and (t - son_dk) * 60 > VERI_ESKI_DK and t >= 7)
    etk = H.get("etkinlikler", [])
    A = ayarlar.oku(sentetik)
    mod = _mod(t, gecmis_gun, A["gun_kapanis"])
    # ---- plan, pencereler, elle blok
    atla, basladim = D["plan_atla"], D["plan_basladim"]
    plan_k = [p for p in (plan or []) if p["id"] not in atla]
    pencereler = []
    if not gecmis_gun:
        pay = pencere.saat_payi(gecmis, gun, H["tip"]) if gecmis else None
        pencereler = pencere.oner(t, etk, pay, H["tip"], kapali=[(p["a"], p["b"]) for p in plan_k])
    elle = None
    if D["elle_blok"] and not gecmis_gun:
        eb = D["elle_blok"]
        elle = {"ad": ELLE_AD.get(eb["kat"], "Odak"), "gecen": max(0, int((now - eb["bas"]) // 60)), "dk": eb["dk"],
                "bas": round((eb["bas"] - d0) / 3600, 3)}
    elle_bloklar = [{"a": round((x["bas"] - d0) / 3600, 3), "b": round((x["bit"] - d0) / 3600, 3),
                     "ad": ELLE_AD.get(x["kat"], "Odak")} for x in D["elle_bloklar"] if x["bit"] > x["bas"]]
    if elle:
        elle_bloklar.append({"a": elle["bas"], "b": round(t, 3), "ad": elle["ad"], "acik": True})
    # ---- öneri
    bosta = H.get("bosta_dk")
    son_ts = d0 + son_dk * 3600 if son_dk is not None else None
    dondu = bool(D["mola_don"] and son_ts and D["mola_don"] >= son_ts - 60)
    oner = None
    if not gecmis_gun:
        oner = oneri.sec(t, etk, H.get("dagitici"), suren=H.get("suren"), elle_blok=elle, tip=H["tip"],
                         yer=H.get("yer_kod"), bosta_dk=bosta, mola_uzat=D["mola_uzat"], mola_dondu=dondu,
                         veri_eski=veri_eski, son_veri=son_dk, plan=plan, kat_dakikalar=H.get("kat_dakikalar"),
                         basladim=basladim, atla=atla, durum=durum, fark=f, pencereler=pencereler,
                         sabah=(mod == "sabah"), mola_pencere=(A["ogle_bas"], A["ogle_bit"]),
                         mola_hedef=A["mola_hedef"], plan_gecikme=A["plan_gecikme"],
                         daginik_esik=A["daginik_esik"])
    mola = oner if oner and oner["kural"] == 2 else None
    uyarilar = []
    if veri_eski and not mola:
        uyarilar.append({"tur": "bad", "metin": f"Laptop verisi gelmiyor · son veri {bicim.saat(son_dk)}"})
    # ---- sıradaki: takvim + plan + pencereler
    siradaki = []
    if not gecmis_gun:
        for e in sorted((e for e in etk if e["b"] > t), key=lambda e: e["a"])[:3]:
            siradaki.append({"a": e["a"], "saat": bicim.saat(e["a"]), "ad": e["ad"], "tur": "takvim",
                             "dk": int(round((e["b"] - e["a"]) * 60))})
        for p in plan_k:
            if p["b"] > t:
                siradaki.append({"a": p["a"], "saat": bicim.saat(p["a"]), "ad": p["kat"], "tur": "plan",
                                 "dk": int(round((p["b"] - p["a"]) * 60)), "kod": PLAN_KOD.get(p["kat"], "diger")})
        for p in pencereler:
            siradaki.append({"a": p["a"], "saat": bicim.saat(p["a"]), "ad": "Pencere", "tur": "pencere", "dk": p["dk"]})
        siradaki = sorted(siradaki, key=lambda x: x["a"])[:4]
    kat = H.get("simdi_kat")
    suren = H.get("suren")
    bloklar = H.get("bloklar", [])
    bilgi = _bilgi(bloklar, kat, suren, t, gecmis_gun)
    halka = None
    if gs and gs.get("nokta"):
        halka = round(min(1.0, (odak or 0) / gs["nokta"]), 3)
    K = {
        "g": gun.isoformat(), "tarih": bicim.tarih(gun), "bugun": not gecmis_gun, "sentetik": sentetik,
        "saat": bicim.saat(simdi), "t": round(t, 3), "mod": mod, "satirlar": A["bugun_satir"],
        "aksam_soru": A["aksam_soru"], "gunu_anlat": A["gunu_anlat"],
        "durum": durum, "durum_ad": DURUM_AD[durum],
        "odak": None if odak is None else int(round(odak)), "suren": suren,
        "kiyas": satir, "fark": f, "bant": b, "gun_sonu": gs, "olcek": olcek,
        "simdi_kat": kat, "oneri": oner, "bilgi": bilgi,
        "serit": {"bloklar": bloklar, "aktif": H.get("aktif_saat", []), "yer": H.get("yer", []),
                  "bas": _serit_bas(bloklar), "bit": 24, "son": son_dk, "veri_eski": veri_eski and not mola,
                  "plan": [{**p, "kod": PLAN_KOD.get(p["kat"], "diger"),
                            "atla": p["id"] in atla} for p in (plan or [])],
                  "elle": elle_bloklar, "askida": D["askida"]},
        "siradaki": siradaki, "pencereler": pencereler, "plan_var": plan is not None,
        "model": M, "dun": H.get("dun"), "uyarilar": uyarilar,
        "son_veri": bicim.saat(son_dk) if son_dk is not None else None,
        "taze": bool(son_dk is not None and (t - son_dk) * 60 <= 20) if not gecmis_gun else False,
        "halka": halka, "tip": H["tip"], "elle": elle, "mola": mola, "askida": D["askida"],
        "sessiz_bit": (dt.datetime.fromtimestamp(D["sessiz_bit"], DEFAULT_TZ).strftime("%H:%M")
                       if D["sessiz_bit"] else None),
        "sorular": D["sorular"],
    }
    _ritim(K, H, D, gecmis, gun, t, sentetik)
    K["simdi_metin"] = simdi_metin(kat, suren, t) if not gecmis_gun else ""
    K["son_blok"] = _bilgi(bloklar, None, None, t, gecmis_gun)
    K["hafta_cubuk"] = _hafta_cubuk(gun, gecmis, K["odak"] if not gecmis_gun else None)
    K["ders"] = _ders_hedefi(simdi, sentetik) if not gecmis_gun else None
    K["sekme"] = sekme_basligi(K)
    K["ilk_bos"] = H.get("son_veri") is None and not gecmis_gun
    return K


def _ritim(K: dict, H: dict, D: dict, gecmis: list[dict], gun: dt.date, t: float, sentetik: bool) -> None:
    """Sabah tahmini, akşam üçlü skoru, kapanış satırları, 20 nokta, benzer günler (PLAN §4.2–4.3)."""
    A = ayarlar.oku(sentetik)
    ta = (H.get("model") or {})
    sabah_nokta = H.get("sabah_nokta")                  # dondurulmuş sabah tahmini (gün içinde değişmez)
    sabah_lo, sabah_hi = H.get("sabah_lo"), H.get("sabah_hi")
    K["tahmin"] = D["tahmin"]
    K["tahmin_acik"] = gunritmi.tahmin_acik(t, K["odak"], D["tahmin"], D["tahmin_gec"], K["bugun"],
                                            A["tahmin_oyunu"], gun.weekday() == 0)
    gs = K["gun_sonu"]
    K["cita"] = ({"lo": gs["lo"], "hi": gs["hi"], "metin": bicim.aralik(gs["lo"], gs["hi"])}
                 if gs and not gs.get("emin_degil") else None)
    # 20 nokta: modelin sabah dağılımı; ▲ = bugünün tahmini gidişi (gerçek + modelin kalan beklentisi)
    K["yirmi"] = None
    if sabah_lo is not None and sabah_hi is not None and not (gs and gs.get("emin_degil")) and K["odak"] is not None:
        noktalar = gunritmi.yirmi_nokta(sabah_lo, sabah_hi)
        egri = ta.get("egri") or []
        kalan = max(0.0, (egri[-1] if egri else 0) - (_at(egri, t) if egri else 0)) if K["bugun"] else 0.0
        gidis = gs["nokta"] if (gs and gs.get("capa")) else K["odak"] + kalan
        K["yirmi"] = {"noktalar": [round(v, 1) for v in noktalar], "gidis": round(gidis, 1),
                      "gecer": gunritmi.gecer(gidis, noktalar)}
    # akşam / kapanmış gün
    bl = K["serit"]["bloklar"]
    K["kapanis"] = (gunritmi.kapanis(bl, t, H.get("etkinlikler", []), (A["ogle_bas"], A["ogle_bit"]))
                    if K["mod"] in ("aksam", "kapandi") else None)
    K["skor"] = None
    if K["mod"] in ("aksam", "kapandi") and K["odak"] is not None:
        sen = D["tahmin"]["dk"] if D["tahmin"] else None
        model = bicim.yuvarla5(sabah_nokta) if sabah_nokta else None
        hafta = _hafta_satirlari(gun, gecmis, sentetik)
        if K["bugun"]:
            hafta.append((gun.isoformat(), sen, model, K["odak"]))
        m, s_ = gunritmi.skor_hafta(hafta)
        K["skor"] = {"sen": sen, "model": model, "gercek": K["odak"], "hafta_model": m, "hafta_sen": s_}
    K["yarina"] = None
    if K["mod"] == "aksam" and K["bugun"]:
        yarin = gun + dt.timedelta(days=1)
        tip_y = (("okul günü" if yarin.weekday() in (1, 3) else gun_tipi(yarin, None)) if sentetik
                 else gun_tipi(yarin, _bugun_yer(yarin)[0]))
        pen_y = pencere.oner(6.0, H.get("etkinlikler_yarin") or [],
                             pencere.saat_payi(gecmis, yarin, tip_y) if gecmis else None, tip_y)
        K["yarina"] = gunritmi.yarina(pen_y, (K["kapanis"] or {}).get("kacan"))
        if K["yarina"]:
            K["yarina"]["ekli"] = bool(kayit.plan(yarin, sentetik))
    K["benzer"] = (gunritmi.benzer_gunler(gun, gecmis, K["odak"], K["tip"]) if not K["bugun"] else [])
    K["soru_listesi"] = [{"id": i, "metin": m, "secenek": list(c)} for i, m, c in kayit.SORULAR]
    if K["mod"] == "sabah" and not K["askida"]:
        K["durum_ad"] = "günaydın · " + (K["tip"] if K["durum"] in ("baslangic", "kayit_yok", "bilinmiyor")
                                          else DURUM_AD[K["durum"]])
    elif K["mod"] == "aksam" and K["bugun"] and not K["askida"]:
        K["durum_ad"] = "gün kapanıyor · " + DURUM_AD[K["durum"]]


def _hafta_satirlari(gun: dt.date, gecmis: list[dict], sentetik: bool) -> list[tuple]:
    """Bu haftanın (Pzt'den dün'e) (gün, sen tahmini, model sabah tahmini, gerçek) satırları."""
    return _satirlar_aralik(gun - dt.timedelta(days=gun.weekday()), gun, gecmis, sentetik)


def _satirlar_aralik(bas: dt.date, gun: dt.date, gecmis: list[dict], sentetik: bool) -> list[tuple]:
    """[bas, gun) arası tahmin yapılmış günlerin (gün, sen, model, gerçek) satırları (Hafta skoru, Keşif karnesi)."""
    out = []
    od = {p["gun"]: p["odak"] for p in gecmis}
    g = bas
    while g < gun:
        T = kayit.durum(g, sentetik)["tahmin"]
        if T and g.isoformat() in od:
            out.append((g.isoformat(), T["dk"], _model_sabah(g, sentetik), od[g.isoformat()]))
        g += dt.timedelta(days=1)
    return out


def _model_sabah(g: dt.date, sentetik: bool) -> float | None:
    if sentetik:
        return 210.0
    try:
        from cfv_site import gelecek as gl
        tp = gl.tahmin_dir() / "donmus" / f"{g.isoformat()}.json"
        return float(gl.tahmin_oku(tp)["nokta"]) if tp.is_file() else None
    except Exception:  # noqa: BLE001
        return None


def _mod(t: float, gecmis: bool, kapanis: float = 4.0) -> str:
    """Ekran kipi. kapanis (Ayarlar 'gün kapanışı'): sabahın başladığı saat; yalnız kip, veri günü değişmez."""
    if gecmis:
        return "kapandi"
    if kapanis <= t < 10:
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
        return f"{bicim.saat_den(bas)} beri · {kat['ad']} · {bicim.sure(suren)} sürüyor"
    if bloklar:
        b = max(bloklar, key=lambda x: x["b"])
        return f"Son blok {bicim.saat(b['a'])}–{bicim.saat(b['b'])} · {bicim.sure(b['dk'])} odak"
    return "Henüz odak bloğu yok"


def simdi_metin(kat: dict | None, suren: int | None, t: float) -> str:
    """Durum satırının devamı: "şu an Terminal, 15:07'den beri". Çip ve "sürüyor" kopyası yerine tek metin."""
    if not kat:
        return ""
    if suren:
        return f"şu an {kat['ad']}, {bicim.saat_den(t - suren / 60)} beri"
    return f"şu an {kat['ad']}"


GUN_KISA = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")


def _hafta_cubuk(gun: dt.date, gecmis: list[dict], bugun_odak: float | None) -> dict:
    """Bu hafta (Pzt–Paz): tamamlanmış günlerin odağı + bugün (yarım) + normal gün (geçmiş PC günlerinin medyanı)."""
    od = {p["gun"]: p["odak"] for p in gecmis}
    pzt = gun - dt.timedelta(days=gun.weekday())
    gunler = []
    for i in range(7):
        g = pzt + dt.timedelta(days=i)
        if g < gun:
            gunler.append({"g": g.isoformat(), "ad": GUN_KISA[i], "odak": od.get(g.isoformat()), "tur": "gecti"})
        elif g == gun and bugun_odak is not None:
            gunler.append({"g": g.isoformat(), "ad": GUN_KISA[i], "odak": bugun_odak, "tur": "bugun"})
        else:
            gunler.append({"g": g.isoformat(), "ad": GUN_KISA[i], "odak": None, "tur": "gelecek"})
    tam = [x["odak"] for x in gunler if x["tur"] == "gecti" and x["odak"] is not None]
    ad = "Bu hafta"
    if not tam:                          # Pazartesi: bu haftanın tam günü yok → geçen hafta (bağlam boş kalmasın)
        ad = "Geçen hafta"
        gpzt = pzt - dt.timedelta(days=7)
        gunler = [{"g": (gpzt + dt.timedelta(days=i)).isoformat(), "ad": GUN_KISA[i],
                   "odak": od.get((gpzt + dt.timedelta(days=i)).isoformat()), "tur": "gecti"} for i in range(7)]
        tam = [x["odak"] for x in gunler if x["odak"] is not None]
    pc = [p["odak"] for p in gecmis if p["odak"] > 0]
    return {"ad": ad, "gunler": gunler, "n": len(tam), "ort": round(sum(tam) / len(tam)) if tam else None,
            "normal": round(statistics.median(pc)) if len(pc) >= 5 else None}


_DERS_ONBELLEK: dict = {}


def _ders_hedefi(simdi: dt.datetime, sentetik: bool) -> dict | None:
    """Haftalık Ders hedefi (Hafta ile aynı ölçüm: ozet → hakem.hedef_durumu). 10 dk önbellek; hata → satır yok."""
    k = (simdi.date(), sentetik)
    o = _DERS_ONBELLEK.get(k)
    if o and simdi.timestamp() - o[0] < 600:
        return o[1]
    try:
        from cfv_site import ozet
        h = next((x for x in ozet.topla(simdi, sentetik)["hedefler"] if x.get("olcu") == "ders_sa"), None)
        v = ({"deger": h["deger"], "hedef": h["hedef"], "taban": h.get("taban"), "durum": h["durum"]}
             if h and h.get("hedef") else None)
    except Exception:  # noqa: BLE001  hedef okunamazsa Bugün yine açılır
        v = None
    _DERS_ONBELLEK.clear()
    _DERS_ONBELLEK[k] = (simdi.timestamp(), v)
    return v


def sekme_basligi(K: dict) -> str:
    if K["bugun"] and K.get("mola"):
        return f"mola {K['mola']['mola']} · CFV"
    if K["bugun"] and K.get("elle"):
        return f"● {K['elle']['ad'].lower()} {K['elle']['gecen']} · CFV"
    if K["bugun"] and K["serit"]["veri_eski"] and K["serit"]["son"] is not None:
        return f"CFV · {bicim.saat_den(K['serit']['son'])} beri veri yok"
    if K["odak"] is None:
        return "CFV"
    if K["mod"] == "aksam" or not K["bugun"]:
        return f"{bicim.sure(K['odak'])} · CFV".replace(" dk", "").replace(" sa", " sa")
    if K["fark"] is not None and abs(K["fark"]) >= 5:
        f = ("+" if K["fark"] > 0 else bicim.EKSI) + str(abs(K["fark"]))
        return f"{f} · {K['saat']} · CFV"
    return f"{bicim.sure(K['odak'])} · {K['saat']} · CFV".replace(" ", " ")


# ------------------------------------------------------------------------------------------- eylemler
EYLEMLER = {"blok_bas", "blok_bitti", "sayilir", "tahmin", "tahmin_gec", "soru", "askiya", "sessiz", "mola_don",
            "mola_uzat", "plan_basladim", "plan_atla", "plan_kaydir", "pencere_al", "pencereleri_al", "yarina_ekle"}


def varsayilan_kat(g: dt.date, sentetik: bool) -> str:
    """Pencereden plana yazılan bloğun kategorisi: okul günü → Ders, değilse Üretim."""
    if sentetik:
        tip = "okul günü" if g.weekday() in (1, 3) else "ev"
    else:
        tip = gun_tipi(g, _bugun_yer(g)[0])
    return "Ders" if tip == "okul günü" else "Üretim"


def _plan_ekle(g: dt.date, yeni: list[tuple[float, float]], sentetik: bool, ts: float) -> list[dict]:
    mevcut = list(kayit.plan(g, sentetik) or [])
    kat = varsayilan_kat(g, sentetik)
    ids = {p["id"] for p in mevcut}
    for a, b in yeni:
        if any(p["a"] < b and a < p["b"] for p in mevcut):      # çakışan pencere yazılmaz
            continue
        i = 0
        while f"p{int(a * 4)}{i}" in ids:
            i += 1
        ids.add(f"p{int(a * 4)}{i}")
        mevcut.append({"id": f"p{int(a * 4)}{i}", "a": a, "b": b, "kat": kat})
    return kayit.plan_yaz(g, mevcut, sentetik, ts=ts)


def eylem(d: dict, simdi: dt.datetime, sentetik: bool, store=None) -> dict:
    """POST /api/eylem: öneri/kapanış düğmeleri → kayit.py (ekle-yalnız). Yalnız bugün (yarına_ekle: yarın)."""
    tur = str(d.get("tur", ""))
    if tur not in EYLEMLER:
        raise ValueError("tur")
    gun, ts = simdi.date(), simdi.timestamp()
    t = simdi.hour + simdi.minute / 60
    if tur == "tahmin" and not (t < gunritmi.TAHMIN_SON_SAAT and kayit.durum(gun, sentetik, ts)["tahmin"] is None
                                and topla(simdi, sentetik, store=store)["tahmin_acik"]):   # arayüzle aynı kural (odak < 60)
        raise ValueError("tahmin kapalı")
    if tur == "sayilir":
        k = (simdi_veri(simdi, sentetik).get("simdi_kat") or {}).get("kod")
        if not k:
            raise ValueError("kategori yok")
        d = {"tur": "sayilir", "kat": k}
    if tur == "plan_kaydir":
        bid = str(d.get("id", ""))
        pl = [dict(p) for p in kayit.plan(gun, sentetik) or []]
        for p in pl:
            if p["id"] == bid:
                p["a"], p["b"] = min(23.75, p["a"] + .5), min(24.0, p["b"] + .5)
                break
        else:
            raise ValueError("id")
        return {"ok": True, "plan": kayit.plan_yaz(gun, pl, sentetik, ts=ts)}
    if tur == "pencere_al":
        a, b = kayit._sayi(d["a"], 0, 24), kayit._sayi(d["b"], 0, 24)
        return {"ok": True, "plan": _plan_ekle(gun, [(a, b)], sentetik, ts)}
    if tur == "pencereleri_al":
        K = topla(simdi, sentetik, store=store)
        return {"ok": True, "plan": _plan_ekle(gun, [(p["a"], p["b"]) for p in K["pencereler"]], sentetik, ts)}
    if tur == "yarina_ekle":
        a, b = kayit._sayi(d["a"], 0, 24), kayit._sayi(d["b"], 0, 24)
        return {"ok": True, "plan": _plan_ekle(gun + dt.timedelta(days=1), [(a, b)], sentetik, ts)}
    o = kayit.olay(gun, kayit.temizle({**d, "tur": tur}), sentetik, ts=ts)
    return {"ok": True, "olay": o["tur"]}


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


_TAKVIM_META: dict = {"anahtar": None, "veri": (frozenset(), frozenset())}
_ORNEK_SON = re.compile(r"_\d{8}(T\d{6}Z)?$")


def _cfv_ic(e: dict) -> bool:
    """cfv'nin kendi yazdığı etkinlik (extendedProperties.private.cfv, ör. 'uyanis'): şeffaf olmasa da hiç sayılmaz."""
    ep = e.get("extendedProperties")
    pr = ep.get("private") if isinstance(ep, dict) else None
    return bool(pr.get("cfv")) if isinstance(pr, dict) else False


def takvim_meta(yol: Path | None = None) -> tuple[frozenset, frozenset]:
    """Ham takvim (salt okunur): (yalnız-okunur takvim kimlikleri, 'müsait' işaretli etkinlik kimlikleri).

    Başkasının takvimi (accessRole=reader), transparency=transparent ve cfv'nin kendi yazdığı (private.cfv, ör. 'Uyandı')
    etkinlikler Tuna'yı meşgul etmez. Başlık okunmaz;
    yalnız kimlik/rol/işaret. Dosya mtime'ı değişmedikçe önbellekten döner."""
    if yol is None:
        yol = Path(os.environ.get("CFV_DATA", "data")) / "raw" / "google-calendar" / "events.json"
    try:
        m = yol.stat().st_mtime_ns
    except OSError:
        return frozenset(), frozenset()
    if _TAKVIM_META["anahtar"] == (str(yol), m):
        return _TAKVIM_META["veri"]
    try:
        d = json.loads(yol.read_text(encoding="utf-8"))
        okur = frozenset(c.get("id") for c in d.get("calendars") or [] if c.get("accessRole") in ("reader", "freeBusyReader"))
        acik = frozenset((e.get("CalendarID"), e.get("id")) for e in d.get("events") or []
                         if e.get("transparency") == "transparent" or _cfv_ic(e))
    except (OSError, ValueError, AttributeError):
        return frozenset(), frozenset()
    _TAKVIM_META.update(anahtar=(str(yol), m), veri=(okur, acik))
    return okur, acik


def takvim_sayilmaz(ext: str | None, payload: dict, meta: tuple[frozenset, frozenset], sure_sa: float) -> str | None:
    """Etkinlik meşgul saymazsa nedeni (tum_gun / baskasinin / musait / hatirlatici), sayarsa None.

    Önce cfv.sqlite payload'ı (cfv-calendar, 5 Ara: access_role, transparency, event_type). Alanlar yoksa (eski ingest)
    ham events.json'dan gelen meta'ya düşer."""
    okur, acik = meta
    cal, _, eid = (ext or "").partition("/")
    cal = payload.get("calendar") or cal
    if payload.get("all_day") or sure_sa >= 20:
        return "tum_gun"
    if "access_role" in payload:
        if payload["access_role"] in ("reader", "freeBusyReader"):
            return "baskasinin"
    elif cal in okur:
        return "baskasinin"
    if "transparency" in payload:
        if payload["transparency"] == "transparent":
            return "musait"
    elif (cal, eid) in acik or (cal, _ORNEK_SON.sub("", eid)) in acik:
        return "musait"
    if payload.get("event_type") in ("workingLocation", "birthday", "task"):
        return "hatirlatici"
    return None


def takvim_bugun(store, gun: dt.date, neden: list | None = None) -> list[dict]:
    """cfv.sqlite (salt okunur) günün Tuna'yı meşgul eden saatli etkinlikleri → {a, b, ad=SINIF}. Başlık çıktıya girmez.

    Sayılmayanlar: tüm gün, başkasının (yalnız okunur) takvimi, 'müsait' işaretli, hatırlatıcı tipi (bkz. takvim_sayilmaz).
    neden verilirse atlananlar oraya (a, b, neden) olarak eklenir (tanı için; başlık yok)."""
    if store is None:
        return []
    out = []
    try:
        with store.conn() as c:
            rows = c.execute("SELECT title, start_utc, end_utc, external_id, payload FROM event WHERE kind='calendar' "
                             "AND local_date=? AND end_utc IS NOT NULL", (gun.isoformat(),)).fetchall()
    except Exception:  # noqa: BLE001  takvim yoksa sayfa yine açılır
        return []
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ)
    meta = None                          # events.json yalnız payload'da rol/işaret alanı olmayan satır varsa okunur
    for title, s, e, ext, pl in rows:
        try:
            a = (dt.datetime.fromisoformat(s.replace("Z", "+00:00")) - d0).total_seconds() / 3600
            b = (dt.datetime.fromisoformat(e.replace("Z", "+00:00")) - d0).total_seconds() / 3600
        except (ValueError, AttributeError):
            continue
        if b <= a:                       # bozuk
            continue
        try:
            P = json.loads(pl) if pl else {}
        except ValueError:
            P = {}
        if not isinstance(P, dict):
            P = {}
        if meta is None and not ("access_role" in P and "transparency" in P):
            meta = takvim_meta()
        n = takvim_sayilmaz(ext, P, meta or (frozenset(), frozenset()), b - a)
        if n:
            if neden is not None:
                neden.append((round(a, 2), round(b, 2), n))
            continue
        ad = "Toplantı" if INSAN_RE.search(title or "") else "Mola" if MOLA_RE.search(title or "") else "Etkinlik"
        out.append({"a": round(max(a, 0), 3), "b": round(min(b, 24), 3), "ad": ad})
    return sorted(out, key=lambda x: x["a"])


def sayan(cat, sayilir=()):
    """"Bu iş sayılır": o gün için seçilen kategoriler odak işi gibi sayılır (dağıtıcı olmaktan çıkar)."""
    if not sayilir:
        return cat
    S = set(sayilir)
    return lambda c, t: ("belge" if (k := cat(c, t)) in S else k)


def _canli_pencere(simdi: dt.datetime, t: float, sayilir: tuple = (), isler: frozenset | None = None) -> dict:
    """current.json + activity kuyruğu: şu anki kategori, süren iş serisi, son 20 dk dağınıklık. Yalnız kategori.
    isler: odak sayılan işler (Ayarlar; varsayılan IS). Yalnız canlı sınıflandırma; geçmiş bloklar değişmez."""
    IS_ = isler if isler is not None else frozenset(ayarlar.oku(False)["odak_isler"])
    from cfv import odak_uyari as ou
    from cfv import worktrack_analiz as wa
    from cfv.sources import worktrack as wt
    out = {"simdi_kat": None, "suren": None, "dagitici": None, "son_veri": None, "bosta_dk": None,
           "kat_dakikalar": None}
    src = ou.SRC
    try:
        rows = ou.read_tail(src / "activity.jsonl", 1 << 20)
    except OSError:
        return out
    rows = ou.acik_pencere(rows, src / "current.json")
    if not rows:
        return out
    ham = wa.Kategorici(wa.load_extra())
    cat = sayan(ham, sayilir)
    now = simdi.timestamp()
    t1 = max(wt.row_span(r)[1] for r in rows)
    aktif = [wt.row_span(r)[1] for r in rows if wt.is_active(r)]
    if aktif:
        out["bosta_dk"] = max(0, int((now - max(aktif)) // 60))
    d0 = dt.datetime.combine(simdi.date(), dt.time(), DEFAULT_TZ).timestamp()
    out["son_veri"] = round(min((t1 - d0) / 3600, t), 3) if t1 > d0 else None
    if now - t1 > 3 * 60:
        return out      # açık pencere bilinmiyor (laptop uykuda / veri gecikti)
    son = max(rows, key=lambda r: wt.row_span(r)[1])
    k = cat(son.get("class"), son.get("title"))
    kh = ham(son.get("class"), son.get("title"))
    out["simdi_kat"] = {"kod": kh, "ad": KAT_AD.get(kh, "Diğer")}
    # süren iş serisi (≤ 2 dk boşluk); 25 dk'yı geçince odak bloğuna girer → gösterilmez
    w = sorted(((s, e, cat(r.get("class"), r.get("title"))) for s, e, r in ou.pencere(rows, t1 - 3600, t1 + 1)),
               key=lambda x: x[0])
    bas, imlec = None, t1
    for s, e, kk in reversed(w):
        if e < imlec - 120:
            break
        if kk in wa.DAGITICI:
            break
        if kk in IS_:
            bas = s
        imlec = min(imlec, s)
    if bas is not None:
        dk = int((t1 - bas) // 60)
        if 1 <= dk < 25:
            out["suren"] = dk
    # son 20 dk: dakika başı sınıf (odak / dağınık / boş)
    dak, kd = [], []
    for i in range(60):                                   # kat_dakikalar 60 dk (plan gecikmesi en çok 60), dağınıklık son 20
        m = t1 - (60 - i) * 60 + 30
        kk = next((c for s, e, c in w if s <= m < e), None)
        kd.append(kk)
        if i >= 40:
            dak.append("d" if kk in wa.DAGITICI else "o" if kk in IS_ else "b" if kk is None else "n")
    m = ou.olc(rows, t1, cat, None)
    neden = ou.nedenler(m)
    out["kat_dakikalar"] = kd
    out["dagitici"] = {"acik": bool({"dagilma", "zapping"} & set(neden)), "daginik": dak.count("d"),
                       "odak": dak.count("o"), "dakikalar": "".join(dak)}
    return out


def _ham_gercek(simdi: dt.datetime, gun: dt.date, t: float, store, canli_d: dict | None,
                sayilir: tuple = ()) -> dict:
    from cfv_site import ozet_veri
    gecmis = gecmis_gunler(min(gun + dt.timedelta(days=1), simdi.date()) if gun < simdi.date() else gun)
    if gun < simdi.date():
        return _gecmis_gun_ham(gun, gecmis, simdi, store)
    cn = canli_d or ozet_veri.canli(simdi, False, sayilir=sayilir)
    yer, misafir = _bugun_yer(gun)
    H = {"gecmis": gecmis, "tip": gun_tipi(gun, yer), "bloklar": _bloklar(cn.get("bloklar", [])), "yer_kod": yer}
    son = cn.get("son")
    H["odak"] = sum(x["dk"] for x in H["bloklar"]) if son is not None else None   # büyük sayı = şeritteki bloklar
    H["ilk"] = min((b["a"] for b in H["bloklar"]), default=None)
    if H["ilk"] is None and son is not None:
        H["ilk"] = _ilk_aktif(cn)
    H.update(_canli_pencere(simdi, t, sayilir))
    if H["son_veri"] is None:
        H["son_veri"] = son
    H["etkinlikler"] = takvim_bugun(store, gun)
    H["etkinlikler_yarin"] = takvim_bugun(store, gun + dt.timedelta(days=1))   # akşam "yarına" penceresi için
    H["yer"] = _yer_serit(yer, misafir)
    H["gun_sonu"] = _gun_sonu(cn)
    H["model"] = _model(cn, H["gun_sonu"])
    H.update(_sabah(cn))
    H["dun"] = _dun(gun, gecmis, False)
    return H


def _sabah(cn: dict) -> dict:
    """Dondurulmuş sabah tahmini: nokta ve P10–P90 (gün içi güncellemeden bağımsız; 20 nokta ve üçlü skor)."""
    ta = cn.get("tahmin")
    if not ta:
        return {}
    n = ta["nokta"]
    return {"sabah_nokta": n, "sabah_lo": (ta.get("lo") or [None])[-1] or n * .75,
            "sabah_hi": (ta.get("hi") or [None])[-1] or n * 1.25}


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


def _kalan(F: list | None, t: float) -> float | None:
    if not F or any(v is None for v in F):
        return None
    return max(0.0, F[-1] - _at(F, t))


def _capa(gs: dict, M: dict, odak: float, t: float) -> tuple[dict, dict]:
    """Gün içi gidiş: şu ana kadarki gerçek sabit + modelin t'den gün sonuna KALAN beklentisi (nokta/P10/P90).
    Gün sonu tahmini hiçbir zaman şu anki gerçekten küçük olamaz. Grafik için gidiş eğrileri de üretilir."""
    kn = _kalan(M.get("egri"), t)
    if kn is None:
        return gs, M
    klo, khi = _kalan(M.get("lo"), t), _kalan(M.get("hi"), t)
    klo = kn * .75 if klo is None else min(klo, kn)
    khi = kn * 1.25 if khi is None else max(khi, kn)
    taban = 5 * math.ceil(odak / 5 - 1e-9)          # 5'e yuvarlama gerçeğin altına düşürmesin
    gs = {**gs, "nokta": max(taban, bicim.yuvarla5(odak + kn)), "lo": max(taban, bicim.yuvarla5(odak + klo)),
          "hi": max(taban, bicim.yuvarla5(odak + khi)), "capa": True}

    def egri(F):
        if not F or any(v is None for v in F):
            return None
        n = len(F) - 1
        f0 = _at(F, t)
        return [(t, odak)] + [(i * 24 / n, odak + F[i] - f0) for i in range(n + 1) if i * 24 / n > t]
    M = {**M, "gidis": egri(M.get("egri")), "gidis_lo": egri(M.get("lo")), "gidis_hi": egri(M.get("hi")),
         "t_capa": t, "cumle": f"Şimdiki gidişle gün sonu {bicim.tahmin(gs['nokta'])}",
         "not": f"100'de 80 ihtimalle {bicim.aralik(gs['lo'], gs['hi'])}"}
    return gs, M


def _model(cn: dict, gs: dict | None) -> dict | None:
    ta = cn.get("tahmin")
    if not ta or not gs:
        return None
    return {"cumle": f"Sabah tahmini gün sonu {bicim.tahmin(gs['nokta'])}",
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
            "sabah_nokta": _model_sabah(gun, False), "dun": _dun(gun, gecmis, False)}


# ------------------------------------------------------------------------------------------- sentetik
def _gecmis_sentetik(gun: dt.date) -> list[dict]:
    """Geçmiş günler (sentetik): eğri ve toplam o günün KENDİ bloklarından (ozet_veri._gun_sentetik; /gun sayfasıyla
    aynı). Eskiden tek profil × toplamdı: Hafta'nın 7 gün şeritleri birebir aynı desende çıkıyordu (cfv-main, 5 Ara)."""
    from cfv_site.ozet_veri import _gun_sentetik
    out = []
    for k in range(1, BAND_HAFTA * 7 + 1):
        g = gun - dt.timedelta(days=k)
        tip = "hafta sonu" if g.weekday() >= 5 else ("okul günü" if g.weekday() in (1, 3) else "ev hafta içi")
        bl = _bloklar(_gun_sentetik(g)["bloklar"])
        egri = egri_bloklardan(bl)
        out.append({"gun": g.isoformat(), "tip": tip, "egri": egri, "odak": egri[-1]})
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
                "sabah_nokta": 210.0, "dun": _dun(gun, gecmis, True)}
    cn = ozet_veri.canli(simdi, True)
    rng = random.Random(gun.toordinal() * 31 + simdi.hour)
    son = cn.get("son")
    bl = _bloklar(cn.get("bloklar", []))
    H = {"gecmis": gecmis, "tip": tip, "bloklar": bl, "odak": sum(x["dk"] for x in bl) if son is not None else None,
         "ilk": 8.6 if son is not None else None, "son_veri": round(t - 2 / 60, 3) if son is not None else None,
         "yer_kod": "okul" if tip == "okul günü" else "ev"}
    mola = tip != "okul günü" and ozet_veri.MOLA_SENTETIK[0] + 20 / 60 <= t < ozet_veri.MOLA_SENTETIK[1]
    if mola and son is not None:          # sentetik öğle molası: PC boşta (kural 2 ve sekme başlığı görünsün)
        H["son_veri"] = ozet_veri.MOLA_SENTETIK[0]
        H["bosta_dk"] = int((t - ozet_veri.MOLA_SENTETIK[0]) * 60)
    elif son is not None and 8 <= t < 23.5:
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
        H["kat_dakikalar"] = [k if c == "o" else "video" if c == "d" else "web-diger" if c == "n" else None for c in dk]
        H["bosta_dk"] = 0
    H["etkinlikler"] = [{"a": 15.75, "b": 16.75, "ad": "Toplantı"}, {"a": 19.0, "b": 19.75, "ad": "Mola"}]
    H["yer"] = _yer_serit("okul" if tip == "okul günü" else "ev", (12.0, 13.0) if tip == "hafta sonu" else None)
    H["gun_sonu"] = _gun_sonu(cn)
    H["model"] = _model(cn, H["gun_sonu"])
    H.update(_sabah(cn))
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
    parca.append(f'<span class="bullet-dolgu" style="--s:{(K["odak"] or 0) / o:.4f}"></span>')
    if gs and not gs.get("emin_degil") and K["bugun"]:
        parca.append(f'<span class="bullet-centik" style="--x:{_yuzde(gs["nokta"], o)}"></span>')
    parca.append('</div>')
    b_et = b if b and b["hi"] >= 5 else None      # normal ≈ 0 → etiket yok (kıyas cümlesi söyler)
    orta = 100 * (b_et["lo"] + b_et["hi"]) / 2 / o if b_et else 50
    et = ['<div class="bullet-et">' + ('<span>0</span>' if orta >= 8 else '')]
    gs_et = gs and not gs.get("emin_degil") and K["bugun"]
    if b_et and gs_et and abs(orta - 100 * gs["nokta"] / o) < 24:
        b_et = None
    if b_et:
        b = b_et
        et.append(f'<span class="et-normal{" kenar-sol" if orta < 8 else " kenar-sag" if orta > 92 else ""}" style="--x:{_yuzde((b["lo"] + b["hi"]) / 2, o)}">normal</span>')
    sag = False
    if gs and not gs.get("emin_degil") and K["bugun"]:
        sag = 100 * gs["nokta"] / o > 72        # sağ kenara yakınsa sağa yasla, ölçek etiketi düşer
        et.append(f'<span class="et-gunsonu{" kenar-sag" if sag else ""}" style="--x:{_yuzde(gs["nokta"], o)}">gün sonu '
                  f'{_e(bicim.tahmin(gs["nokta"]))}</span>')
    if not sag:
        et.append(f'<span class="et-son">{int(o // 60)} sa</span>')
    et.append('</div>')
    return "".join(parca) + "".join(et)


def _dugme(x: dict, sinif: str = "dugme") -> str:
    ek = "".join(f' data-{k}="{_e(v)}"' for k, v in x.items() if k in ("dk", "id", "a", "b", "kat", "cevap", "acik"))
    return (f'<button type="button" class="{sinif}{" birincil" if x.get("birincil") else ""}" '
            f'data-eylem="{_e(x["eylem"])}"{ek}>{_e(x["ad"])}</button>')


def oneri_html(K: dict) -> str:
    """Tek satır öneri: solda accent çizgi, cümle + düğmeler. Kutu ve "Öneri" etiketi yok (sadelik §3.2)."""
    o = K["oneri"]
    if not o:
        return ""
    ek = ""
    if o["kural"] == 2:          # mola sayacı: dakika dakika ilerler, hedefte amber
        oran = min(1.0, o["mola"] / max(1, o["hedef"]))
        ek = (f'<div class="mola-iz{" amber" if o.get("amber") else ""}" aria-hidden="true">'
              f'<span style="--s:{oran:.3f}"></span></div>')
    btn = "".join(_dugme(x) for x in o["butonlar"])
    sinif = " amber" if o.get("amber") else ""
    return (f'<div class="oneri-sol"><p class="oneri-cumle{sinif}" data-kural="{o["kural"]}">{_e(o["cumle"])}</p>{ek}</div>'
            f'<div class="dugmeler">{btn}</div><p class="oneri-durum" role="status" hidden></p>')


def kapanis_html(K: dict) -> str:
    """Akşam / kapanmış gün kartı: + iyi · − kaçan · → yarına; bugünse [Yarını kur] [Günü anlat ›]."""
    C = K.get("kapanis") or {}
    sat = []
    if C.get("iyi"):
        sat.append(f'<li><b class="isaret arti" aria-label="iyi">+</b><span>{_e(C["iyi"]["metin"])}</span></li>')
    if C.get("kacan"):
        sat.append(f'<li><b class="isaret eksi" aria-label="kaçan">−</b><span>{_e(C["kacan"]["metin"])}</span></li>')
    Y = K.get("yarina")
    if Y:
        d = (('<span class="ekli">eklendi</span>' if Y.get("ekli") else
              _dugme({"ad": "Yarına ekle", "eylem": "yarina_ekle", "a": Y["a"], "b": Y["b"]}, "dugme kucuk")))
        sat.append(f'<li><b class="isaret ok" aria-label="yarına">→</b><span>{_e(Y["metin"])}</span>{d}</li>')
    if not sat:
        sat.append('<li class="sessiz">Bugün odak bloğu yok.</li>')
    alt = ""
    if K["bugun"]:
        anlat = ('<button type="button" class="dugme" data-ac="sayfa-anlat">Günü anlat ›</button>'
                 if K.get("gunu_anlat", True) else "")
        alt = f'<div class="dugmeler"><a class="dugme birincil" href="/gun/yarin">Yarını kur</a>{anlat}</div>'
    return f'<ul class="kapanis">{"".join(sat)}</ul>{alt}<p class="oneri-durum" role="status" hidden></p>'


def sag_kart(K: dict) -> str:
    """Hero'nun sağ kartı: gün/sabah → öneri; akşam/kapanmış gün → kapanış (elle blok açıksa öneri önde)."""
    if K["mod"] in ("aksam", "kapandi") and not (K["oneri"] and K["oneri"]["kural"] == 1):
        return kapanis_html(K)
    return oneri_html(K)


def sorular_html(K: dict) -> str:
    if not (K["bugun"] and K["mod"] == "aksam" and K.get("aksam_soru", True)):
        return ""
    sat = []
    for q in K["soru_listesi"]:
        cv = K["sorular"].get(q["id"])
        ad = {"evet": "Evet", "hayir": "Hayır"}
        dg = "".join(f'<button type="button" class="secenek{" secili" if cv == c else ""}" data-eylem="soru" '
                     f'data-id="{_e(q["id"])}" data-cevap="{_e(c)}" aria-pressed="{"true" if cv == c else "false"}">'
                     f'{_e(ad.get(c, c))}</button>' for c in q["secenek"])
        sat.append(f'<li><span>{_e(q["metin"])}</span><span class="secenekler" role="group">{dg}</span></li>')
    return f'<p class="etiket">Üç soru</p><ul class="sorular">{"".join(sat)}</ul>'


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
            if s["tur"] == "plan":
                continue
            a = s["a"]
            gelecek.append(f'<span class="s-gelecek s-{_e(s["tur"])}" style="left:{x(a)};width:{gen(a, a + s["dk"] / 60)}">'
                           f'<em>{_e(s["ad"].lower() if s["tur"] == "pencere" else s["ad"])}</em></span>')
    elle = "".join(f'<span class="s-elle{" acik" if e.get("acik") else ""}" style="left:{x(e["a"])};width:{gen(e["a"], e["b"])}"'
                   f' data-bilgi="{_e(bicim.saat(e["a"]) + "–" + bicim.saat(e["b"]) + " · elle · " + e["ad"])}"></span>'
                   for e in S.get("elle") or [] if e["b"] > e["a"])
    plan = "".join(f'<span class="p-blok p-{_e(p["kod"])}{" atla" if p.get("atla") else ""}" '
                   f'style="left:{x(p["a"])};width:{gen(p["a"], p["b"])}"><em>{_e(p["kat"])}</em></span>'
                   for p in S.get("plan") or [])
    yer_var = len({y["ad"] for y in S.get("yer") or []}) > 1
    yer = "" if not yer_var else "".join(f'<span class="y-{_e(y["tur"])}" style="left:{x(y["a"])};width:{gen(max(y["a"], a0), min(y["b"], t))}">'
                  f'<em>{_e(y["ad"])}</em></span>' for y in S.get("yer") or [] if min(y["b"], t) > max(y["a"], a0))
    eksen = "".join(f'<span style="left:{x(h)}">{h:02d}</span>' for h in range(a0 + (a0 % 3 and 3 - a0 % 3), a1 + 1, 3))
    simdi = (f'<span class="s-simdi" style="left:{x(t)}"><b>{_e(K["saat"])}</b></span>' if K["bugun"] else "")
    dolu = x(t)
    pl = bool(plan)
    return (f'<div class="serit{" plan-var" if pl else ""}{"" if yer_var else " yer-yok"}{" askida" if S.get("askida") else ""}" style="--dolu:{dolu}" '
            f'data-bas="{a0}" data-bit="{a1}">'
            + ('<span class="serit-ad ad-plan">plan</span>' if pl else '')
            + '<span class="serit-ad ad-sen">sen</span>' + ('<span class="serit-ad ad-yer">yer</span>' if yer_var else '')
            + '<div class="serit-alan">' + (f'<div class="serit-plan">{plan}</div>' if pl else '')
            + f'<div class="serit-sen"><div class="serit-gecmis">{"".join(sen)}{elle}</div>'
            f'{"".join(gelecek)}</div><div class="serit-yer">{yer}</div>{simdi}'
            f'<div class="serit-eksen">{eksen}</div></div></div>')


def sonra_html(K: dict) -> str:
    """Şeridin altındaki tek satır: "Sonra 15:45 Toplantı 1 sa · 16:45 Üretim 1 sa 15". Sıradaki listesinin yerine.
    Sırada bir şey yoksa (ya da geçmiş gün) son blok. Bloğa dokununca JS bu satıra bloğun bilgisini yazar."""
    if K["bugun"] and K["siradaki"]:
        oge = " · ".join(f'<span class="nw">{_e(x["saat"])} {_e("boş pencere" if x["tur"] == "pencere" else x["ad"])} '
                         f'{_e(bicim.sure(x["dk"]))}</span>' for x in K["siradaki"][:3])
        return f'<b>Sonra</b> {oge}'
    return _e(K["son_blok"])


def model_svg(M: dict, W: int = 400, H: int = 110, eksen: bool = False) -> str:
    """Birikimli: gerçek (2 px accent), model (1,5 px kesik), model aralığı (açık accent bant), normal (gri)."""
    capa = M.get("gidis") is not None
    seri = [v for k in ("gercek", "egri", "normal") + (() if capa else ("hi",)) for v in (M.get(k) or [])
            if v is not None] + [v for _, v in (M.get("gidis_hi") or M.get("gidis") or [])]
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
    def cift(pts):
        return [(X(h * 4), Y(v)) for h, v in pts if h >= a0]
    if capa:
        hi, lo = cift(M.get("gidis_hi") or M["gidis"]), cift(M.get("gidis_lo") or M["gidis"])
        if hi and lo:
            d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in hi) + " L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in reversed(lo)) + "Z"
            parca.append(f'<path class="m-aralik" d="{d}"/>')
    elif M.get("lo") and M.get("hi"):
        lo = [(X(i), Y(v)) for i, v in enumerate(M["lo"]) if v is not None and i / 4 >= a0]
        hi = [(X(i), Y(v)) for i, v in enumerate(M["hi"]) if v is not None and i / 4 >= a0]
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in hi) + " L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in reversed(lo)) + "Z"
        parca.append(f'<path class="m-aralik" d="{d}"/>')
    if M.get("normal"):
        parca.append(f'<path class="m-normal" d="{yol(M["normal"])}"/>')
    if M.get("egri"):
        eg = M["egri"]
        if capa:                         # sabah tahmini yalnız şimdiye kadar; sonrası gidiş
            n = len(eg) - 1
            eg = [v if i * 24 / n <= M["t_capa"] + 1e-9 else None for i, v in enumerate(eg)]
        parca.append(f'<path class="m-model" d="{yol(eg)}"/>')
    if capa:
        g = cift(M["gidis"])
        parca.append('<path class="m-model m-gidis" d="' + " ".join(
            f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(g)) + '"/>')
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
            f'<p class="kart-cumle">{_e(M["cumle"])}</p>{yirmi_html(K)}'
            f'<div class="model-cizim">{model_svg(M)}<span class="m-et">normal</span></div>'
            f'<p class="not">{_e(M["not"])}</p>')


def yirmi_html(K: dict) -> str:
    """Modelin 20 olası günü (○ geçilen değil · ● geçilen) + "Modelin 20 gününden N'ini geçer". Emin değilse yok."""
    Y = K.get("yirmi")
    if not Y:
        return ""
    n = Y["gecer"]
    nok = "".join(f'<i class="{"gecti" if i < n else ""}"></i>' for i in range(20))
    return (f'<div class="yirmi" role="img" aria-label="Modelin 20 gününden {n} tanesini geçer">{nok}'
            f'<span class="yirmi-et">şimdiki gidiş {_e(bicim.tahmin(Y["gidis"]))}</span></div>'
            f'<p class="not yirmi-not">Noktalar modelin sabah gördüğü 20 olası gün · şimdiki gidiş '
            f'{n}{_e(_iyelik_ek(n))} geçer</p>')


def _iyelik_ek(n: int) -> str:
    """13'ünü · 2'sini · 6'sını · 1'ini (iyelik + belirtme)"""
    i = oneri._iyelik(n)
    return f"'{i}n{i[-1]}"


_OK = '<svg class="ok" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg>'


def _t_satir(ad: str, alt: str, cizim: str, deger: str, aciklama: str, href: str | None = None,
             ac: str | None = None, sinif: str = "") -> str:
    ic = (f'<span class="t-ad">{_e(ad)}{f"<small>{_e(alt)}</small>" if alt else ""}</span>'
          f'<span class="t-gr" aria-hidden="true">{cizim}</span><span class="t-dg">{deger}</span>'
          f'<span class="t-ac">{_e(aciklama)}</span>{_OK}')
    if ac:
        return f'<button type="button" class="t-satir{sinif}" data-ac="{_e(ac)}">{ic}</button>'
    if href is None:                      # bağlantısız satır (Hafta hedefleri, gelecek gün): ok yok
        return f'<div class="t-satir t-durgun{sinif}">{ic.replace(_OK, "<span></span>")}</div>'
    return f'<a class="t-satir{sinif}" href="{_e(href)}">{ic}</a>'


def _mini_gun(saatlik: list[float], mx: float | None = None) -> str:
    """06–24 saatlik odak çubukları. mx verilirse ortak ölçek (Hafta'nın 7 günü birbiriyle kıyaslanır)."""
    mx = mx or max(saatlik[6:] + [1])
    return '<span class="m-gun">' + "".join(f'<i style="--h:{v / mx:.2f}"></i>' for v in saatlik[6:]) + '</span>'


def _mini_hafta(HC: dict) -> str:
    vals = [x["odak"] for x in HC["gunler"] if x["odak"] is not None] + [HC["normal"] or 0]
    mx = max(vals + [60]) * 1.1
    cub = "".join(f'<i class="c-{x["tur"]}{" c-bos" if x["odak"] is None else ""}" style="--h:{(x["odak"] or 0) / mx:.2f}"'
                  f' title="{_e(x["ad"])}"></i>' for x in HC["gunler"])
    nrm = (f'<b class="c-normal" style="--y:{HC["normal"] / mx:.2f}"></b>' if HC["normal"] else "")
    return f'<span class="m-hafta">{cub}{nrm}</span>'


def _mini_yirmi(Y: dict) -> str:
    return '<span class="m-yirmi">' + "".join(f'<i class="{"gecti" if i < Y["gecer"] else ""}"></i>' for i in range(20)) + '</span>'


def _mini_bullet(v: float, taban: float | None, hedef: float) -> str:
    mx = max(v, hedef, taban or 0) * 1.15 or 1
    tb = f'<b class="mb-taban" style="--x:{100 * taban / mx:.1f}%"></b>' if taban else ""
    return (f'<span class="m-bullet"><i style="--s:{min(1.0, v / mx):.3f}"></i>{tb}'
            f'<b class="mb-hedef" style="--x:{100 * hedef / mx:.1f}%"></b></span>')


def _sa1(v: float) -> str:
    return f"{v:.1f}".replace(".", ",").replace(",0", "")


def tablo_html(K: dict) -> str:
    """Kıvılcım tablosu (Tufte): ad · kelime boyu grafik · değer · kelime. Dün · Bu hafta · Model · Ders hedefi.
    Her satır kendi sayfasına açılır. Geçmiş günde: önceki gün + benzer 3 gün."""
    sat = []
    for u in K.get("uyarilar", []):
        sat.append(_t_satir("Uyarı", "", "", "", u["metin"], href="/kesif", sinif=" t-uyari"))
    sec = set(K["satirlar"] if "satirlar" in K else ayarlar.VARSAYILAN["bugun_satir"])   # Ayarlar: görünen satırlar
    d = K.get("dun") if "dun" in sec or not K["bugun"] else None
    if d:
        gd = dt.date.fromisoformat(d["g"])
        sat.append(_t_satir("Dün" if K["bugun"] else "Önceki gün", bicim.tarih(gd), _mini_gun(d["saatlik"]),
                            _e(bicim.sure(d["odak"])), d["durum_ad"], href=f"/gun/{d['g']}"))
    if K["bugun"]:
        HC = K.get("hafta_cubuk") if "hafta" in sec else None
        if HC:
            sat.append(_t_satir(HC["ad"], f"{HC['n']} gün" if HC["n"] else "veri yok", _mini_hafta(HC),
                                f"ort {_e(bicim.sure(HC['ort']))}" if HC["ort"] is not None else "—",
                                f"normal {bicim.sure(HC['normal'])}" if HC["normal"] else "", href="/hafta"))
        Y, S = K.get("yirmi"), K.get("skor")
        if K.get("model") and "model" in sec:
            if Y:
                n = Y["gecer"]
                kel = "çoğunu geçiyorsun" if n >= 14 else "ortadasın" if n >= 7 else "çoğunun altında"
            else:
                kel = "model emin değil"
            if S and S["hafta_model"] + S["hafta_sen"]:
                kel = f"bu hafta Model {S['hafta_model']} – Sen {S['hafta_sen']}"
            sat.append(_t_satir("Model", "20 olası gün", _mini_yirmi(Y) if Y else "",
                                f"{Y['gecer']}/20" if Y else "—", kel, ac="sayfa-model"))
        D = K.get("ders") if "ders" in sec else None
        if D:
            v = D["deger"]
            sat.append(_t_satir("Ders", "haftalık hedef",
                                _mini_bullet(v, D.get("taban"), D["hedef"]) if v is not None else "",
                                f"{_sa1(v)} / {_sa1(D['hedef'])} sa" if v is not None else "—", D["durum"], href="/hafta"))
    else:
        mx = max([b["odak"] for b in K.get("benzer") or []] + [K["odak"] or 0, 60])
        for b in K.get("benzer") or []:
            sat.append(_t_satir(b["tarih"], "benzer gün", f'<span class="m-tek"><i style="--s:{b["odak"] / mx:.3f}"></i></span>',
                                _e(bicim.sure(b["odak"])), "", href=f"/gun/{b['g']}"))
    return "".join(sat)


def parcalar(K: dict) -> dict:
    return {"bullet": bullet(K), "oneri": sag_kart(K), "serit": serit(K), "sonra": sonra_html(K), "tablo": tablo_html(K)}


def api(K: dict) -> dict:
    """/api/kokpit gövdesi: sayılar + HTML parçaları. Model eğrileri parçada (SVG) olduğu için ham dizi gitmez."""
    v = {k: K[k] for k in ("g", "tarih", "bugun", "saat", "mod", "durum", "durum_ad", "odak", "suren", "kiyas",
                           "fark", "simdi_kat", "simdi_metin", "bilgi", "son_veri", "taze", "halka", "sekme", "sentetik",
                           "askida")}
    v["mola"] = K["mola"]["mola"] if K.get("mola") else None
    v["amber"] = bool(K.get("mola") and K["mola"].get("amber"))
    return {"v": v, "parca": parcalar(K)}


def tahmin_html(K: dict) -> str:
    """Sabah: önce tahmin et, sonra gör. 15 dk adımlı kaydırıcı · [Kilitle] · geç (PLAN §4.2)."""
    if K["tahmin_acik"]:
        # başlangıç değeri sabit 240: modelin çıtası görünmeden tahmin (çapa etkisi yok)
        return (f'<div class="tahmin" id="tahmin"><label for="tahmin-k">Sence?</label>'
                f'<input type="range" id="tahmin-k" min="0" max="600" step="15" value="240" '
                f'aria-valuetext="{_e(bicim.sure(240))}">'
                f'<output for="tahmin-k" id="tahmin-o">{_e(bicim.sure(240))}</output>'
                f'<button type="button" class="dugme birincil" data-eylem="tahmin">Kilitle</button>'
                f'<button type="button" class="bag" data-eylem="tahmin_gec">geç</button></div>')
    if K.get("tahmin"):
        return f'<p class="tahmin-not">Senin tahminin {_e(bicim.sure(K["tahmin"]["dk"]))}</p>'
    return ""


def skor_html(K: dict) -> str:
    S = K.get("skor")
    if not S:
        return ""
    p = []
    if S["sen"] is not None:
        p.append(f'sen {_e(bicim.sure(S["sen"]))}')
    if S["model"] is not None:
        p.append(f'sabah tahmini {_e(bicim.tahmin(S["model"]))}')
    p.append(f'gerçek <b>{_e(bicim.sure(S["gercek"]))}</b>')
    return f'<p class="skor" id="skor">{" · ".join(p)}</p>'          # haftalık Model–Sen: tablodaki Model satırı


def _ust_hero(K: dict) -> str:
    ilk_not = ('<p class="ilk-not">İlk laptop verisi ~15 dk içinde gelir.</p>' if K.get("ilk_bos") else "")
    sm = K.get("simdi_metin") or ""
    durum = (f'<div class="durum" id="durum">{_nokta(K["durum"])}<span id="durum-ad">{_e(K["durum_ad"])}</span>'
             f'<span id="simdi"{"" if sm else " hidden"}>{_e(sm)}</span></div>')
    sayi = (f'<button type="button" class="sayi" id="sayi" data-ac="sayfa-dakika" aria-label="Bugünün dakikaları">'
            f'<span class="sayi-ic" id="sayi-ic">{hero_sayi(K)}</span></button>')
    kiyas = f'<p class="kiyas" id="kiyas">{_e(K["kiyas"])}</p>'
    bullet_ = f'<div class="bullet" id="p-bullet">{bullet(K)}</div>'
    if K["mod"] == "sabah" and K["bugun"]:
        c = K.get("cita")
        gizli = " gizli" if K["tahmin_acik"] and c else ""
        cita = (f'<p class="cita{gizli}" id="cita">{_e(c["metin"])}</p>' if c
                else '<p class="cita bos" id="cita">Model bugün emin değil</p>')
        simdi_ = (f'<p class="kiyas" id="kiyas">Şimdiye kadar {_e(bicim.sure(K["odak"]))} · {_e(K["kiyas"])}</p>'
                  if K["odak"] else kiyas)
        return (f'{durum}<p class="etiket cita-et">Bugünün çıtası</p>{cita}{tahmin_html(K)}{simdi_}{ilk_not}'
                f'<span hidden><span id="sayi-ic"></span></span>')
    if K["mod"] in ("aksam", "kapandi"):
        return f'{durum}{sayi}{skor_html(K)}{kiyas}{bullet_}'
    return f'{durum}{sayi}{kiyas}{ilk_not}{bullet_}'


def anlat_html(K: dict) -> str:
    """Günü anlat: 5 kart (sayı + şerit · model vs ben · en uzun an · en büyük kaçak · yarına). Otomatik ilerlemez;
    masaüstünde ve azaltılmış harekette liste, mobilde yatay kaydırma (scroll-snap). Ayarlardan kapatılabilir."""
    if not (K["bugun"] and K["mod"] == "aksam" and K.get("gunu_anlat", True)):
        return ""
    C, Y, S = K.get("kapanis") or {}, K.get("yarina"), K.get("skor") or {}
    n_blok = len(K["serit"]["bloklar"])
    kart = [("Bugün", f'{bicim.sure(K["odak"] or 0)}', f"{n_blok} odak bloğu · {K['durum_ad'].split(' · ')[-1]}",
             '<div class="anlat-serit">' + "".join(
                 f'<i style="left:{100 * (b["a"] - 6) / 18:.1f}%;width:{100 * (b["b"] - b["a"]) / 18:.1f}%"></i>'
                 for b in K["serit"]["bloklar"] if b["b"] > 6) + '</div>'),
            ("Model vs Ben", (f'sabah tahmini {bicim.tahmin(S["model"])}' if S.get("model") else "model yok"),
             (f'gerçek {bicim.sure(S["gercek"])}' + (f' · sen {bicim.sure(S["sen"])}' if S.get("sen") is not None else ""))
             if S else "", model_svg(K["model"]) if K.get("model") else ""),
            ("En uzun an", bicim.sure(C["iyi"]["dk"]) if C.get("iyi") else "—",
             C["iyi"]["metin"] if C.get("iyi") else "Bugün odak bloğu yok", ""),
            ("En büyük kaçak", bicim.sure(C["kacan"]["dk"]) if C.get("kacan") else "—",
             C["kacan"]["metin"] if C.get("kacan") else "30 dk'yı geçen ara yok", ""),
            ("Yarına bir değişiklik", "→", Y["metin"] if Y else "Yarın için pencere bulunamadı", "")]
    li = "".join(f'<li class="anlat-kart"><p class="etiket">{_e(a)}</p><p class="anlat-sayi">{_e(b)}</p>'
                 f'<p class="kart-cumle">{_e(c)}</p>{d}</li>' for a, b, c, d in kart)
    return (f'<dialog class="alt-sayfa anlat" id="sayfa-anlat" aria-labelledby="sa-b"><div class="tutamak"></div>'
            f'<form method="dialog"><button class="kapat" aria-label="Kapat">×</button></form>'
            f'<h2 id="sa-b">Günü anlat</h2><ol class="anlat-kartlar">{li}</ol></dialog>')


def tarih_menu(K: dict) -> str:
    """Üst çubuktaki tarihe dokununca açılan menü: 1 sa sessiz · günü askıya al (yalnız bugün) · nasıl okunur."""
    oge = []
    if K["bugun"]:
        oge.append(_dugme({"ad": f"Sessiz · {K['sessiz_bit']}'e kadar · kaldır", "eylem": "sessiz", "dk": 0}, "menu-oge")
                   if K.get("sessiz_bit") else _dugme({"ad": "1 sa sessiz", "eylem": "sessiz", "dk": 60}, "menu-oge"))
        oge.append(_dugme({"ad": "Askıdan çıkar" if K["askida"] else "Günü askıya al", "eylem": "askiya",
                           "acik": 0 if K["askida"] else 1}, "menu-oge"))
    oge.append('<button type="button" class="menu-oge" data-ac="sayfa-nasil">Nasıl okunur</button>')
    return "".join(oge)


def _nasil_sayfa(K: dict) -> str:
    return (f'<dialog class="alt-sayfa" id="sayfa-nasil" aria-labelledby="sn-b"><div class="tutamak"></div>'
            f'<form method="dialog"><button class="kapat" aria-label="Kapat">×</button></form>'
            f'<h2 id="sn-b">Nasıl okunur</h2><p class="kart-cumle">Büyük sayı bugünkü odak dakikası '
            f'(25 dk ve üstü bloklar). “Normal”, aynı gün tipinin ({_e(K["tip"])}) aynı saatteki orta yarısıdır '
            f'(son 8 haftanın P25–P75’i).</p><p class="not">Çubukta gri bant normal, mavi dolgu sen. Köşeli alan şimdiki '
            f'gidişle gün sonu aralığı, koyu çentik gün sonu tahmini (şu ana kadarki odak + modelin kalan beklentisi). '
            f'Şeritte mavi blok odak, gri dağınık; bloğa dokununca bilgisi şeridin altına yazılır, ikinci dokunuş '
            f'dakikaları açar. Alttaki satırların her biri kendi sayfasına açılır.</p></dialog>')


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
            f'<h2 id="sm-b">Model vs Ben</h2><p class="kart-cumle">{_e(M["cumle"])}</p>{yirmi_html(K)}'
            f'<div class="model-cizim buyuk">{model_svg(M, 800, 260)}</div>'
            f'<div class="model-eksen">{"".join(f"<span>{h:02d}</span>" for h in range(6, 25, 3))}</div>'
            f'<p class="not">Düz mavi: bugün gerçekleşen birikimli odak. Kesik: sabah tahmininin '
            f'beklediği yol ({_e(M.get("ad") or "model")}); şimdiden sonrası şimdiki gidiş (gerçek + modelin kalan '
            f'beklentisi). Açık mavi: gidişin aralığı. Gri: normal gün. {_e(M["not"])}.</p>'
            f'<p><a class="bag" href="/ayrinti/bugun-model-vs-ben.html">Tam karşılaştırma</a></p></dialog>')


def sayfa(K: dict, nonce: str, etag: str = "") -> str:
    """Sadelik (Faz 2.5): 3 bölge — hero + tek satır öneri · şerit + "Sonra" · kıvılcım tablosu (akşam: + üç soru)."""
    from cfv_site import kabuk
    sor = sorular_html(K)
    gov = (f'<main class="bugun mod-{_e(K["mod"])}" id="bugun" data-g="{_e(K["g"])}" data-bugun="{int(K["bugun"])}" '
           f'data-halka="{K["halka"] if K["halka"] is not None else ""}" data-taze="{int(K["taze"])}" data-mola="{int(bool(K.get("mola")))}" data-etag="{_e(etag)}">'
           f'<section class="hero">{_ust_hero(K)}'
           f'<div class="oneri-satir" id="p-oneri"{"" if (K["bugun"] or K.get("kapanis")) else " hidden"}>{sag_kart(K)}</div></section>'
           f'<section class="gun-serit"><div id="p-serit">{serit(K)}</div>'
           f'<p class="sonra" id="p-sonra">{sonra_html(K)}</p></section>'
           f'<section class="tablo" id="p-tablo">{tablo_html(K)}</section>'
           + ('<p class="t-duzenle"><a href="/ayarlar#bugun_satir">satırları düzenle</a></p>' if K["bugun"] else '')
           + (f'<section class="sorular-bolum" id="p-sorular">{sor}</section>' if sor else '')
           + f'{_dakika_sayfa(K)}{_model_sayfa(K)}{_nasil_sayfa(K)}{anlat_html(K)}</main>')
    return kabuk.sayfa(
        baslik=K["sekme"], govde=gov, sekme="bugun", gun=K["g"], bugun_mu=K["bugun"],
        tazelik=K["son_veri"], taze=K["taze"], css=("tablo.css", "kokpit.css"), js=("kokpit.js",), nonce=nonce,
        sentetik=K["sentetik"], menu=tarih_menu(K))


def simdi_veri(simdi_: dt.datetime | None = None, sentetik: bool = True) -> dict:
    return simdi(simdi_, sentetik)


def simdi(simdi_: dt.datetime | None = None, sentetik: bool = True) -> dict:
    """/api/simdi (30 sn): şu anki kategori + süren seri. Yalnız kategori adı; başlık yok."""
    simdi_ = simdi_ or dt.datetime.now(DEFAULT_TZ)
    t = simdi_.hour + simdi_.minute / 60
    if sentetik:
        H = _ham_sentetik(simdi_, simdi_.date(), t)
        return {"simdi_kat": H.get("simdi_kat"), "suren": H.get("suren"), "metin": simdi_metin(H.get("simdi_kat"), H.get("suren"), t)}
    P = _canli_pencere(simdi_, t, tuple(kayit.durum(simdi_.date(), False, simdi_.timestamp())["sayilir"]))
    return {"simdi_kat": P["simdi_kat"], "suren": P["suren"], "metin": simdi_metin(P["simdi_kat"], P["suren"], t)}
