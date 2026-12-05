"""Yarını kur (PLAN §4.4, Faz 2): plan düzenleyici. GET /gun/yarin, /plan/<g> → sayfa · POST /api/plan → kaydet.

    veri(g, sentetik, store, bugun)      → dict (sayfanın tek veri kaynağı; test için)
    sayfa(g, sentetik, store, nonce, bugun) → tam HTML (kabuk içinde; plan.css + plan.js)
    kaydet(g, bloklar, sentetik, bugun)  → {"ok", "bloklar", "toplam", "surum"}; g yalnız bugün/yarın

Plan yoksa sayfa pencere.oner'in en çok 3 penceresiyle dolu açılır ("öneri", kaydedilmemiş). Gerçekçi odak aralığı:
sentetikte 210 dk ±%25; gerçekte son 8 haftada aynı gün tipinin gün sonu odağının P25–P75'i (yetersizse satır gizli).
Gizlilik: takvim yalnız SINIF adıyla (Toplantı/Mola/Etkinlik), serbest metin yok, sağlık verisi hiç okunmaz.
JS'e veri data-* öznitelikleriyle geçer (CSP: satır içi script yok).
"""

from __future__ import annotations

import datetime as dt
import html
import json
import math

from cfv.timeutil import DEFAULT_TZ
from cfv_site import bicim, kabuk, kayit, kokpit, pencere

SENTETIK_ODAK = 210          # dk, ±%25
EKSEN_BAS, EKSEN_BIT = 6, 24
YARIN_ILK = 9.0              # [+ blok] yarın için aramaya bu saatten başlar
KAT_SINIF = {"Ders": "ders", "Üretim": "uretim", "Operasyon": "operasyon", "Öğrenme": "ogrenme", "Diğer": "diger"}
SENTETIK_TAKVIM = [{"a": 15.75, "b": 16.75, "ad": "Toplantı"}, {"a": 19.0, "b": 19.75, "ad": "Mola"}]

CARPI = ('<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>')


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _tarih(g) -> dt.date:
    if isinstance(g, dt.datetime):
        return g.date()
    if isinstance(g, dt.date):
        return g
    return dt.date.fromisoformat(str(g))


def _tip_sentetik(g: dt.date) -> str:
    return "hafta sonu" if g.weekday() >= 5 else ("okul günü" if g.weekday() in (1, 3) else "ev hafta içi")


def toplam_dk(bloklar: list[dict]) -> int:
    return int(round(sum((b["b"] - b["a"]) * 60 for b in bloklar)))


def kisalt_sayisi(bloklar: list[dict], hi: float | None) -> int:
    """Aralığın üstüne çıkan planı aralığa indirmek için en az kaç blok kısaltılmalı (en uzundan başlayarak;
    bir blok en çok 15 dk'ya kadar kısalır). Aşım yoksa 0."""
    if hi is None:
        return 0
    asim = toplam_dk(bloklar) - hi
    if asim <= 0:
        return 0
    k = 0
    for b in sorted(bloklar, key=lambda x: x["a"] - x["b"]):
        k += 1
        asim -= (b["b"] - b["a"]) * 60 - 15
        if asim <= 0:
            break
    return k


def asim_metni(bloklar: list[dict], hi: float | None) -> str:
    k = kisalt_sayisi(bloklar, hi)
    if not k:
        return ""
    return f"Planladığın {bicim.sure(toplam_dk(bloklar))} · aralığın üstünde: {k} bloğu kısalt"


def olcek_dk(lo, hi, toplam: int) -> int:
    o = max(360, (hi or 0) + 60, toplam + 30)
    return int(60 * math.ceil(o / 60))


# ------------------------------------------------------------------------------------------- veri
def sigdir(oneriler: list[dict], hi: float | None) -> list[dict]:
    """Öneri gerçekçi aralığın üstüne çıkmasın: toplam > hi iken kısalabilen en düşük skorlu blok 15 dk kısalır; hiçbiri
    en kısa sürenin altına inmeden kısalamıyorsa en zayıfı atılır. Kayıtlı plana dokunulmaz; yalnız ilk öneri."""
    if not hi:
        return oneriler
    out = [dict(o) for o in oneriler]
    while out and sum((o["b"] - o["a"]) * 60 for o in out) > hi + 1e-6:
        kisalir = [x for x in out if x["b"] - x["a"] - 0.25 >= pencere.EN_KISA - 1e-9]
        if kisalir:                       # önce kısalt (blok sayısı kalsın), hiçbiri kısalamıyorsa en zayıfı at
            o = min(kisalir, key=lambda x: (x.get("skor", 0), -x["a"]))
            o["b"] = round(o["b"] - 0.25, 2)
            o["dk"] = int(round((o["b"] - o["a"]) * 60))
        else:
            out.remove(min(out, key=lambda x: (x.get("skor", 0), -x["a"])))
    return out


def veri(g, sentetik: bool, store, bugun, simdi: dt.datetime | None = None) -> dict:
    g, bugun = _tarih(g), _tarih(bugun)
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    if sentetik:
        tip = _tip_sentetik(g)
        gecmis = kokpit._gecmis_sentetik(g)
        etk = [dict(e) for e in SENTETIK_TAKVIM]
        lo = bicim.yuvarla5(SENTETIK_ODAK * .75)
        hi = bicim.yuvarla5(SENTETIK_ODAK * 1.25)
    else:
        yer, _ = kokpit._bugun_yer(g)
        tip = kokpit.gun_tipi(g, yer)
        gecmis = kokpit.gecmis_gunler(bugun)
        etk = [{"a": e["a"], "b": e["b"], "ad": e["ad"]} for e in kokpit.takvim_bugun(store, g)]
        b = kokpit.bant(gecmis, g, tip, 24.0) if gecmis else None
        if b and b["gun_hi"] >= 30:
            lo, hi = bicim.yuvarla5(b["gun_lo"]), bicim.yuvarla5(b["gun_hi"])
        else:
            lo = hi = None
    bugun_mu = g == bugun
    t = (simdi.hour + simdi.minute / 60) if bugun_mu else float(EKSEN_BAS)
    kat0 = "Ders" if tip == "okul günü" else "Üretim"
    kayitli = kayit.plan(g, sentetik)
    if kayitli is None:
        pay = pencere.saat_payi(gecmis, g, tip) if gecmis else None
        oneriler = sigdir(pencere.oner(t, etk, pay, tip, en_cok=3), hi)
        bloklar = [{"id": f"o{i + 1}", "a": p["a"], "b": p["b"], "kat": kat0} for i, p in enumerate(oneriler)]
    else:
        bloklar = [dict(b) for b in kayitli]
    ilk = min([b["a"] for b in bloklar] + [e["a"] for e in etk] + [EKSEN_BAS])
    bas = max(0, min(EKSEN_BAS, int(math.floor(ilk))))
    toplam = toplam_dk(bloklar)
    return {
        "g": g.isoformat(), "bugun": bugun.isoformat(), "bugun_mu": bugun_mu, "sentetik": sentetik,
        "tarih": bicim.tarih(g), "tip": tip, "lo": lo, "hi": hi,
        "bloklar": bloklar, "takvim": etk, "kaydedildi": kayitli is not None,
        "surum": kayit.plan_surum_sayisi(g, sentetik), "kat_varsayilan": kat0,
        "toplam": toplam, "asim": asim_metni(bloklar, hi), "olcek": olcek_dk(lo, hi, toplam),
        "eksen": [bas, EKSEN_BIT], "t": round(t, 3) if bugun_mu else None,
        "ilk": (math.ceil(t * 4 - 1e-9) / 4) if bugun_mu else YARIN_ILK,
    }


# ------------------------------------------------------------------------------------------- HTML
def _yuzde(x: float, a0: float, a1: float) -> str:
    return f"{max(0.0, min(100.0, 100 * (x - a0) / (a1 - a0))):.3f}%"


def _gen(a: float, b: float, a0: float, a1: float) -> str:
    return f"{max(0.0, min(100.0, 100 * (b - a) / (a1 - a0))):.3f}%"


def serit_html(V: dict) -> str:
    a0, a1 = V["eksen"]
    oneri = "" if V["kaydedildi"] else " oneri"
    plan = "".join(
        f'<button type="button" class="p-blok k-{KAT_SINIF.get(b["kat"], "diger")}{oneri}" data-id="{_e(b["id"])}" '
        f'style="left:{_yuzde(b["a"], a0, a1)};width:{_gen(b["a"], b["b"], a0, a1)}" '
        f'aria-label="{_e(b["kat"])} {_e(bicim.saat(b["a"]))}–{_e(bicim.saat(b["b"]))}, oklarla 15 dk kaydır">'
        f'<span>{_e(b["kat"])}</span></button>' for b in V["bloklar"])
    tk = "".join(f'<span class="t-blok" style="left:{_yuzde(e["a"], a0, a1)};width:{_gen(e["a"], e["b"], a0, a1)}">'
                 f'<em>{_e(e["ad"])}</em></span>' for e in V["takvim"] if e["b"] > a0)
    eksen = "".join(f'<span style="left:{_yuzde(h, a0, a1)}">{h:02d}</span>'
                    for h in range(a0 + (-a0) % 3, a1 + 1, 3))
    simdi = (f'<span class="p-simdi" style="left:{_yuzde(V["t"], a0, a1)}" aria-hidden="true"></span>'
             if V["t"] is not None and a0 <= V["t"] <= a1 else "")
    return (f'<div class="p-serit"><span class="p-ad ad-plan">plan</span><span class="p-ad ad-takvim">takvim</span>'
            f'<div class="p-alan" id="p-alan"><div class="p-plan" id="p-plan" style="--n:{a1 - a0}">{plan}</div>'
            f'<div class="p-takvim">{tk}</div>{simdi}<div class="p-eksen">{eksen}</div></div></div>')


def satir_html(b: dict) -> str:
    sec = "".join(f'<option{" selected" if k == b["kat"] else ""}>{_e(k)}</option>' for k in kayit.PLAN_KAT)
    dk = int(round((b["b"] - b["a"]) * 60))
    i = _e(b["id"])
    return (f'<li class="blok" data-id="{i}"><span class="b-saat">{_e(bicim.saat(b["a"]))}–{_e(bicim.saat(b["b"]))}</span>'
            f'<span class="b-dk">{_e(bicim.sure(dk))}</span>'
            f'<select class="b-kat k-{KAT_SINIF.get(b["kat"], "diger")}" data-id="{i}" aria-label="Kategori">{sec}</select>'
            f'<span class="b-ayar b-ayar-a" role="group" aria-label="Başlangıç"><span class="b-et">başla</span>'
            f'<button type="button" class="b-dugme" data-id="{i}" data-uc="a" data-d="-1" '
            f'aria-label="Başlangıcı 15 dk erkene al">−15</button>'
            f'<button type="button" class="b-dugme" data-id="{i}" data-uc="a" data-d="1" '
            f'aria-label="Başlangıcı 15 dk geciktir">+15</button></span>'
            f'<span class="b-ayar b-ayar-b" role="group" aria-label="Bitiş"><span class="b-et">bitir</span>'
            f'<button type="button" class="b-dugme" data-id="{i}" data-uc="b" data-d="-1" '
            f'aria-label="Bitişi 15 dk erkene al">−15</button>'
            f'<button type="button" class="b-dugme" data-id="{i}" data-uc="b" data-d="1" '
            f'aria-label="Bitişi 15 dk uzat">+15</button></span>'
            f'<button type="button" class="b-sil" data-id="{i}" aria-label="Bloğu kaldır">{CARPI}</button></li>')


def bullet_html(V: dict) -> str:
    o, lo, hi = V["olcek"], V["lo"], V["hi"]
    bant = (f'<span class="pb-bant" id="pb-bant" style="--x:{100 * lo / o:.2f}%;--w:{100 * (hi - lo) / o:.2f}%"></span>'
            if lo is not None else "")
    et = (f'<span class="pb-et-aralik" id="pb-et-aralik" style="--x:{100 * (lo + hi) / 2 / o:.2f}%">gerçekçi aralık</span>'
          if lo is not None else "")
    return (f'<div class="pb-iz">{bant}<span class="pb-dolgu{" asti" if V["asim"] else ""}" id="pb-dolgu" '
            f'style="--s:{min(1.0, V["toplam"] / o):.4f}"></span></div>'
            f'<div class="pb-et"><span>0</span>{et}<span class="pb-et-son" id="pb-son">{o // 60} sa</span></div>')


def sayfa(g, sentetik: bool, store, nonce: str, bugun, simdi: dt.datetime | None = None) -> str:
    V = veri(g, sentetik, store, bugun, simdi)
    gd = _tarih(V["g"])
    if V["bugun_mu"]:
        h1 = f"Bugünün planı · {V['tarih']} · {V['tip']}"
    else:
        h1 = f"Yarın · {V['tarih']} · {V['tip']}"
    yarin = (_tarih(V["bugun"]) + dt.timedelta(days=1))
    sec = (f'<nav class="p-gun" aria-label="Plan günü">'
           f'<a href="/plan/{_e(V["bugun"])}"{" aria-current=page" if V["bugun_mu"] else ""}>Bugün</a>'
           f'<a href="/gun/yarin"{" aria-current=page" if gd == yarin else ""}>Yarın</a></nav>')
    aralik = ""
    if V["lo"] is not None:
        kaynak = ("örnek veri" if sentetik else f"son 8 haftanın {V['tip']} günleri, orta yarı")
        aralik = (f'<p class="p-aralik">Gerçekçi odak: <b id="p-aralik">{_e(bicim.aralik(V["lo"], V["hi"]))}</b>'
                  f'<span class="p-kaynak">{_e(kaynak)}</span></p>')
    oneri_not = ("" if V["kaydedildi"] else "Öneri · kaydedince plan olur")
    durum = f'Kaydedildi · {V["surum"]}. sürüm' if V["kaydedildi"] else ""      # öneri notu liste başında
    veri_oz = {
        "g": V["g"], "bloklar": json.dumps(V["bloklar"], ensure_ascii=False, separators=(",", ":")),
        "takvim": json.dumps(V["takvim"], ensure_ascii=False, separators=(",", ":")),
        "lo": "" if V["lo"] is None else V["lo"], "hi": "" if V["hi"] is None else V["hi"],
        "eksen": f'{V["eksen"][0]},{V["eksen"][1]}', "kaydedildi": int(V["kaydedildi"]), "surum": V["surum"],
        "kat": V["kat_varsayilan"], "ilk": V["ilk"], "t": "" if V["t"] is None else V["t"],
    }
    dat = " ".join(f'data-{k}="{_e(v)}"' for k, v in veri_oz.items())
    gov = (f'<main class="sutun plan" id="plan" {dat}>'
           f'<div class="sayfa-bas p-bas"><div><p class="etiket">{"Bugünü kur" if V["bugun_mu"] else "Yarını kur"}</p><h1>{_e(h1)}</h1>{aralik}</div>{sec}</div>'
           f'<section class="p-toplam" aria-live="polite"><p class="p-planlanan">Planladığın '
           f'<b id="p-toplam">{_e(bicim.sure(V["toplam"]))}</b></p>{bullet_html(V)}'
           f'<p class="p-asim" id="p-asim"{"" if V["asim"] else " hidden"}>{_e(V["asim"])}</p></section>'
           f'<section class="p-serit-kap">{serit_html(V)}'
           f'<p class="p-ipucu">Bloğu sürükle ya da seçip ← → ile 15 dk kaydır</p></section>'
           f'<section class="p-liste-kap"><div class="p-liste-bas"><p class="etiket">Bloklar</p>'
           f'<p class="p-oneri-not" id="p-oneri-not"{"" if oneri_not else " hidden"}>{_e(oneri_not)}</p></div>'
           f'<ul class="p-liste" id="p-liste">{"".join(satir_html(b) for b in V["bloklar"])}</ul>'
           f'<p class="sessiz p-bos" id="p-bos"{" hidden" if V["bloklar"] else ""}>Plan boş. [+ blok] sıradaki boş '
           f'pencereye 1 sa ekler.</p>'
           f'<div class="p-eylem"><button type="button" class="dugme" id="p-ekle">+ blok</button>'
           f'<button type="button" class="dugme birincil" id="p-kaydet">Kaydet</button></div>'
           f'<p class="p-durum" id="p-durum" role="status">{_e(durum)}</p></section>'
           f'{"<footer class=alt-not-sade><span class=cip>Örnek veri</span></footer>" if sentetik else ""}</main>')
    baslik = ("Bugünün planı · CFV" if V["bugun_mu"] else "Yarını kur · CFV")
    return kabuk.sayfa(baslik, gov, "bugun", css=("plan.css",), js=("plan.js",), nonce=nonce, sentetik=sentetik)


# ------------------------------------------------------------------------------------------- kayıt
def kaydet(g, bloklar, sentetik: bool, bugun) -> dict:
    """POST /api/plan. g yalnız bugün ya da yarın; bloklar kayit.plan_temizle'den geçer, çakışma reddedilir."""
    try:
        g, bugun = _tarih(g), _tarih(bugun)
    except (TypeError, ValueError) as h:
        raise ValueError("tarih") from h
    if g not in (bugun, bugun + dt.timedelta(days=1)):
        raise ValueError("yalnız bugün ya da yarın planlanır")
    if not isinstance(bloklar, list) or not all(isinstance(b, dict) for b in bloklar):
        raise ValueError("bloklar")
    if len(bloklar) > 12:
        raise ValueError("en çok 12 blok")
    try:
        temiz = kayit.plan_temizle(bloklar)
    except (KeyError, TypeError) as h:
        raise ValueError("blok") from h
    for x, y in zip(temiz, temiz[1:]):
        if y["a"] < x["b"]:
            raise ValueError("çakışan blok")
    ids = [b["id"] for b in temiz]
    if len(set(ids)) != len(ids):
        for i, b in enumerate(temiz):
            b["id"] = f"b{i}"
    yazilan = kayit.plan_yaz(g, temiz, sentetik)
    return {"ok": True, "bloklar": yazilan, "toplam": toplam_dk(yazilan), "surum": kayit.plan_surum_sayisi(g, sentetik)}
