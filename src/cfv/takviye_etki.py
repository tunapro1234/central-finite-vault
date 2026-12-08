"""Takviye sonrası: n-of-1 kıyas (sağlık verisi; çıktıyı yalnız /saglik okur, site hesap yapmaz).

    python -m cfv.takviye_etki [--bugun YYYY-AA-GG] [--cikti yol]     (gece zincirinde, günde bir)

Her takviye olayı (diet.jsonl tip=takviye, saatli ya da saatsiz) için ölçülenler:
    odak_{2,4,8}   olay saatinden sonraki 2/4/8 saatte PC odak dakikası (worktrack odak_bloklari.tsv)
    tel_{2,4,8}    aynı pencerede telefon aktif saat (verim/telefon-saatlik.tsv, telefon_aktif)
    yatis, uyku    o gecenin yatış saati (18:00'dan dakika) ve süresi (uyku.tsv)
    ertesi_kcal    ertesi gün kcal (diet.jsonl)
    uyari          o gün gelen odak uyarısı sayısı (odak-uyari.json; durum dosyası 30 gün tuttuğu için sayılar
                   bu dosyanın uyari_gun alanında birikir)
Saatsiz olay (saat yok ya da kaynak "eski", cfv-main 8 Ara) yalnız gün SONRASI sonuçlarda kullanılır: o gecenin
yatış/uyku ve ertesi gün kcal. Saat pencereleri ve aynı günün uyarı sayısı (uyarı takviyeden önce gelmiş olabilir) dışarıda.

Baz çizgi (cfv-main, 8 Ara): olaydan önceki 28 günün HİÇ takviye olmayan, aynı yer tipindeki (konum/gunler.tsv
karar: EV/OKUL; olay günü başka/bilinmiyorsa yer şartı yok) günlerinde, AYNI saat penceresindeki değerlerin medyanı.
Bu şartla 3 günden az kalırsa "bu takviyenin olmadığı günler"e düşer (baz="gevsek"). Fark = olay − baz.
Takviye başına: olay sayısı, ayrı ISO hafta sayısı, ölçü başına fark medyanı ve yön. ESIK_OLAY olay ve ESIK_HAFTA
hafta dolmadan "yeterli": false → site yalnız yön ve n gösterir. Her zaman n-of-1, düşük güven: nedensellik değil.

Çıktı: <CFV_DATA>/processed/saglik/takviye-etki.json (CFV_TAKVIYE_ETKI). Ham metin yok: takviye adı, tarih, sayı.
Girdi dosyalarında "synthetic" işareti varsa çıktıya "sentetik": true yazılır (site sentetik kipte yalnız onu okur).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import statistics
from pathlib import Path

from cfv import beslenme as bs

PENCERE_GUN = 28
SAATLER = (2, 4, 8)
ESIK_OLAY, ESIK_HAFTA = 8, 3
BAZ_EN_AZ = 3
# |fark medyanı| bundan küçükse yön "=" (ölçü birimiyle)
YON_ESIK = {"odak": 5.0, "tel": 0.25, "yatis": 15.0, "uyku": 0.25, "ertesi_kcal": 100.0, "uyari": 0.5}
OLCULER = tuple(f"odak_{h}" for h in SAATLER) + tuple(f"tel_{h}" for h in SAATLER) + (
    "yatis", "uyku", "ertesi_kcal", "uyari")


# ------------------------------------------------------------------ yollar
def yollar() -> dict[str, Path]:
    from cfv import db
    d = db.data_dir() / "processed"
    return {
        "diet": Path(os.environ.get("CFV_SITE_DIET") or d / "saglik" / "diet.jsonl"),
        "uyku": Path(os.environ.get("CFV_SITE_UYKU") or d / "saglik" / "uyku.tsv"),
        "telefon": Path(os.environ.get("CFV_VERIM", "/srv/cfv/verim")) / "telefon-saatlik.tsv",
        "odak": d / "worktrack" / "odak_bloklari.tsv",
        "wt_gun": d / "worktrack" / "gunluk.tsv",
        "uyari": d / "worktrack" / "odak-uyari.json",
        "yer": Path(os.environ.get("CFV_KONUM", "/srv/cfv/konum")) / "gunler.tsv",
        "cikti": Path(os.environ.get("CFV_TAKVIYE_ETKI") or d / "saglik" / "takviye-etki.json"),
    }


def _tsv(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        satirlar = [s for s in f if not s.startswith("#")]
    return list(csv.DictReader(satirlar, delimiter="\t"))


def _f(v) -> float | None:
    return bs._sayi(v if v not in ("", None) else None)


def _dt(gun: str, hm: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(f"{gun} {hm}")
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ kaynaklar (yalnız tarih/saat/sayı)
def telefon_oku(p: Path) -> tuple[dict[tuple[str, int], float], set[str]]:
    saat, gunler = {}, set()
    for r in _tsv(p):
        try:
            k = (r["tarih"], int(r["saat"]))
        except (KeyError, TypeError, ValueError):
            continue
        saat[k] = min(1.0, max(0.0, _f(r.get("telefon_aktif")) or 0.0))
        gunler.add(r["tarih"])
    return saat, gunler


def odak_oku(bloklar: Path, wt_gun: Path) -> tuple[list[tuple[dt.datetime, dt.datetime]], set[str]]:
    out = []
    for r in _tsv(bloklar):
        a, b = _dt(r.get("gun"), r.get("basla")), _dt(r.get("gun"), r.get("bitis"))
        if a and b:
            out.append((a, b if b >= a else b + dt.timedelta(days=1)))
    return out, {r["gun"] for r in _tsv(wt_gun) if r.get("gun")}


def uyku_oku(p: Path) -> dict[str, dict]:
    out = {}
    for r in _tsv(p):
        g, u, s = r.get("gece"), r.get("uyuma"), _f(r.get("süre_sa"))
        try:
            yat = dt.datetime.fromisoformat(u) if u else None
            gece = dt.date.fromisoformat(g)
        except (TypeError, ValueError):
            continue
        dk = (yat - dt.datetime.combine(gece, dt.time(18))).total_seconds() / 60 if yat else None
        out[g] = {"yatis": dk if dk is not None and 0 <= dk <= 18 * 60 else None, "uyku": s}
    return out


def yer_oku(p: Path) -> dict[str, str]:
    return {r["tarih"]: r["karar"] for r in _tsv(p) if r.get("tarih") and r.get("karar") in ("EV", "OKUL")}


def uyari_oku(p: Path, onceki: dict) -> tuple[dict[str, int], str | None]:
    """Durum dosyası son 30 günü tutar: önceki çıktının sayımlarıyla birleştir. Kapsam başı = görülen ilk uyarı günü."""
    say = dict(onceki.get("uyari_gun") or {})
    bas = onceki.get("uyari_bas")
    try:
        L = json.loads(p.read_text(encoding="utf-8")).get("gonderilen") or []
    except (OSError, ValueError, AttributeError):
        L = []
    taze: dict[str, int] = {}
    for x in L:
        z = str(x.get("zaman") or "")[:10] if isinstance(x, dict) else ""
        if len(z) == 10:
            taze[z] = taze.get(z, 0) + 1
    say.update(taze)              # dosyanın kapsadığı günler dosyadan (en güncel)
    if taze:
        bas = min(bas, min(taze)) if bas else min(taze)
    return say, bas


# ------------------------------------------------------------------ ölçüm
def _odak_dk(bloklar, a: dt.datetime, b: dt.datetime) -> float:
    return sum(max(0.0, (min(e, b) - max(s, a)).total_seconds() / 60) for s, e in bloklar if s < b and e > a)


def _tel_saat(saat: dict, a: dt.datetime, b: dt.datetime) -> float:
    t, top = a.replace(minute=0, second=0, microsecond=0), 0.0
    while t < b:
        u = t + dt.timedelta(hours=1)
        pay = (min(u, b) - max(t, a)).total_seconds() / 3600
        top += pay * saat.get((t.date().isoformat(), t.hour), 0.0)
        t = u
    return top


def olc(K: dict, gun: dt.date, hm: str | None) -> dict[str, float | None]:
    """Bir gün (+ isteğe bağlı saat) için tüm ölçüler; veri yoksa None."""
    t = gun.isoformat()
    o: dict[str, float | None] = dict.fromkeys(OLCULER)
    if hm:
        a = _dt(t, hm)
        for h in SAATLER:
            b = a + dt.timedelta(hours=h)
            if t in K["odak_gun"]:
                o[f"odak_{h}"] = _odak_dk(K["odak"], a, b)
            if t in K["tel_gun"]:
                o[f"tel_{h}"] = _tel_saat(K["tel"], a, b)
    u = K["uyku"].get(t) or {}
    o["yatis"], o["uyku"] = u.get("yatis"), u.get("uyku")
    o["ertesi_kcal"] = (K["kcal"].get((gun + dt.timedelta(days=1)).isoformat()))
    if K["uyari_bas"] and t >= K["uyari_bas"] and t <= K["bugun"].isoformat():
        o["uyari"] = float(K["uyari"].get(t, 0))
    return o


def _baz_gunleri(K: dict, gun: dt.date, ad: str) -> tuple[list[dt.date], str]:
    once = [gun - dt.timedelta(days=i) for i in range(1, PENCERE_GUN + 1)]
    yer = K["yer"].get(gun.isoformat())
    ayni_yer = [d for d in once if yer is None or K["yer"].get(d.isoformat()) == yer]
    siki = [d for d in ayni_yer if d.isoformat() not in K["takviye_gun"]]
    if len(siki) >= BAZ_EN_AZ:
        return siki, "siki"
    return [d for d in ayni_yer if (d.isoformat(), ad) not in K["takviye_ad_gun"]], "gevsek"


def _yon(olcu: str, fark: float | None) -> str | None:
    if fark is None:
        return None
    esik = YON_ESIK[olcu.split("_")[0] if olcu.startswith(("odak", "tel")) else olcu]
    return "=" if abs(fark) < esik else ("↑" if fark > 0 else "↓")


def hesapla(Y: dict[str, Path], bugun: dt.date, onceki: dict | None = None) -> dict:
    diet = bs.diet_oku(Y["diet"], False)
    tel, tel_gun = telefon_oku(Y["telefon"])
    odak, odak_gun = odak_oku(Y["odak"], Y["wt_gun"])
    uyari, uyari_bas = uyari_oku(Y["uyari"], onceki or {})
    olaylar = [k for k in diet["takviye"] if k["tarih"] <= bugun.isoformat()]
    K = {"tel": tel, "tel_gun": tel_gun, "odak": odak, "odak_gun": odak_gun, "uyku": uyku_oku(Y["uyku"]),
         "kcal": {g["tarih"]: g["kcal"] for g in diet["gun"] if g["kcal"] is not None},
         "uyari": uyari, "uyari_bas": uyari_bas, "yer": yer_oku(Y["yer"]), "bugun": bugun,
         "takviye_gun": {k["tarih"] for k in diet["takviye"]},
         "takviye_ad_gun": {(k["tarih"], k["ad"]) for k in diet["takviye"]}}
    gruplar: dict[str, list[dict]] = {}
    for k in olaylar:
        gruplar.setdefault(k["ad"], []).append(k)
    out = []
    for ad, L in gruplar.items():
        fark: dict[str, list[float]] = {o: [] for o in OLCULER}
        gevsek = 0
        for k in L:
            gun = dt.date.fromisoformat(k["tarih"])
            v = olc(K, gun, k["saat"])
            if not k["saat"]:
                v["uyari"] = None          # saatsiz: aynı gün ölçüsü olaydan önce olabilir
            bazlar, tur = _baz_gunleri(K, gun, ad)
            gevsek += tur == "gevsek"
            B = [olc(K, d, k["saat"]) for d in bazlar]
            for o in OLCULER:
                deg = [b[o] for b in B if b[o] is not None]
                if v[o] is not None and len(deg) >= BAZ_EN_AZ:
                    fark[o].append(v[o] - statistics.median(deg))
        hafta = {dt.date.fromisoformat(k["tarih"]).isocalendar()[:2] for k in L}
        yeterli = len(L) >= ESIK_OLAY and len(hafta) >= ESIK_HAFTA
        olcu = {}
        for o, F in fark.items():
            m = statistics.median(F) if F else None
            olcu[o] = {"n": len(F), "yon": _yon(o, m), "fark": round(m, 2) if (m is not None and yeterli) else None}
        out.append({"ad": ad, "n": len(L), "n_saatli": sum(1 for k in L if k["saat"]), "hafta": len(hafta),
                    "son": max(k["tarih"] for k in L), "yeterli": yeterli, "baz_gevsek": gevsek, "olcu": olcu})
    out.sort(key=lambda r: (-r["n"], r["ad"]))
    return {"uretim": dt.datetime.now().isoformat(timespec="seconds"), "bugun": bugun.isoformat(),
            "sentetik": bool(diet.get("sentetik")), "pencere_gun": PENCERE_GUN, "esik": [ESIK_OLAY, ESIK_HAFTA],
            "takviye": out, "uyari_gun": dict(sorted(uyari.items())), "uyari_bas": uyari_bas}


def yaz(sonuc: dict, p: Path) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(sonuc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def oku(p: Path | None = None, sentetik_sart: bool | None = None) -> dict | None:
    """Site tarafı: yalnız okur. Sentetik kipte sentetik işaretsiz dosya yok sayılır."""
    p = p or yollar()["cikti"]
    if sentetik_sart is None:
        sentetik_sart = os.environ.get("CFV_SITE_REQUIRE_SYNTHETIC") == "1"
    try:
        S = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(S, dict) or (sentetik_sart and S.get("sentetik") is not True):
        return None
    return S


def sentetik_girdi(dizin: Path, diet: Path, uyku: Path, bugun: dt.date, gun: int = 120, seed: int = 5) -> dict[str, Path]:
    """Gerçekle ilgisi olmayan sonuç dosyaları (telefon, odak, yer, uyarı) + yollar. 'Takviye A' sabahları odak bloğu
    getirir ki kart dolu görünsün. Testler ve önizleme için."""
    import random
    r = random.Random(seed)
    dizin.mkdir(parents=True, exist_ok=True)
    tk = {(k["tarih"], k["ad"]) for k in bs.diet_oku(diet, False)["takviye"]}
    tel = ["tarih\tsaat\ttelefon_aktif"]
    odak = ["tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin\tdagitici_pay\tworkmode_ortusme_dk\thost"]
    wtg, yer, uy = ["gun\taktif_dk\todak_dk"], ["tarih\tgün\tkarar"], []
    for i in range(gun, -1, -1):
        d = bugun - dt.timedelta(days=i)
        t = d.isoformat()
        for h in range(24):
            tel.append(f"{t}\t{h:02d}\t{int(8 <= h <= 23 and r.random() < 0.35)}")
        bl = [(r.randint(10, 19), r.choice((45, 60, 90, 120))) for _ in range(r.randint(0, 3))]
        if (t, "Takviye A") in tk:
            bl.append((9, r.choice((60, 90, 120))))
        for s, dk in bl:
            a = dt.datetime.combine(d, dt.time(s, 0))
            b = a + dt.timedelta(minutes=dk)
            odak.append(f"tespit\t{t}\t{a:%H:%M}\t{b:%H:%M}\t{dk}\t{dk}\tgelistirme\t0\t0\tsentetik")
        wtg.append(f"{t}\t300\t{sum(x[1] for x in bl)}")
        yer.append(f"{t}\t-\t{'OKUL' if d.weekday() < 5 else 'EV'}")
        if i <= 25:
            uy += [{"zaman": f"{t}T{r.randint(10, 22):02d}:00:00", "neden": "sentetik"} for _ in range(r.randint(0, 2))]
    Y = {"diet": diet, "uyku": uyku, "telefon": dizin / "telefon-saatlik.tsv", "odak": dizin / "odak_bloklari.tsv",
         "wt_gun": dizin / "gunluk.tsv", "uyari": dizin / "odak-uyari.json", "yer": dizin / "gunler.tsv"}
    for k, L in (("telefon", tel), ("odak", odak), ("wt_gun", wtg), ("yer", yer)):
        Y[k].write_text("# synthetic=1\n" + "\n".join(L) + "\n", encoding="utf-8")
    Y["uyari"].write_text(json.dumps({"synthetic": True, "gonderilen": uy}), encoding="utf-8")
    return Y


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bugun", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--cikti", type=Path)
    a = ap.parse_args(argv)
    Y = yollar()
    if a.cikti:
        Y["cikti"] = a.cikti
    onceki = oku(Y["cikti"], False) or {}
    S = hesapla(Y, a.bugun, onceki)
    yaz(S, Y["cikti"])
    print(json.dumps({"takviye": len(S["takviye"]), "olay": sum(t["n"] for t in S["takviye"]),
                      "yeterli": sum(t["yeterli"] for t in S["takviye"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
