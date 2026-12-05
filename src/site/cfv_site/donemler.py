"""/zaman dönem bantları (RAPOR §3.5): üstte iki sıra, okul yılı gibi uzun dönemler (sıra 0) ve gezi/sezon gibi kısa
dönemler (sıra 1). Tıklayınca o döneme inilir.

Kaynak (gerçek kip):
  1. processed/instagram-v4/_yapi.json: Tuna'nın y-* albümleri. Albümün fotoğraf tarihlerinin ortadaki %80'i
     ≤ 400 günse dönem sayılır (konu albümleri yıllara yayılır, onlar elenir). Başlık albümün kendi başlığıdır.
  2. Düzeltme dosyası (isteğe bağlı) /var/lib/cfv-site/donemler.json (CFV_SITE_DONEMLER):
       {"ekle": [{"ad": "...", "a": "YYYY-MM-DD", "b": "YYYY-MM-DD", "sira": 0}],
        "gizle": ["y-albüm-anahtarı", ...], "ad": {"y-albüm-anahtarı": "Görünen ad"}}
  3. Okul dönemi önerisi: `python -m cfv_site.donemler oner [--kuru]` takvimdeki ders serilerinden (haftalık tekrar
     eden, 4–18 hafta süren, hafta içi gündüz etkinlik) ve konum/gunler.tsv OKUL günlerinden "2026 Güz" gibi
     dönemler çıkarır, düzeltme dosyasının "ekle" listesine "kaynak": "okul-tespit" ile yazar (önceki tespitlerin
     yerine; elle eklenenlere dokunmaz). Tuna yanlışını "gizle" listesine adını yazarak gizler. Takvim başlıkları
     yalnız bellekte gruplanır, hiçbir yere yazılmaz; DB salt okunur.
Sağlık sözcüğü geçen başlık gösterilmez. Sentetik kipte uydurma dönemler döner (repo herkese açık).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

EN_UZUN_GUN = 400          # albümün çekirdek aralığı bundan uzunsa dönem değil, konu albümü
UZUN_DONEM_GUN = 120       # bundan uzun dönem üst sıraya (okul yılı gibi)
_TARIH = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_onb: dict = {}


def duzeltme_yolu() -> Path:
    return Path(os.environ.get("CFV_SITE_DONEMLER", "/var/lib/cfv-site/donemler.json"))


def _imza(*yollar: Path) -> tuple:
    out = []
    for p in yollar:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


def albumlerden(yapi: dict) -> list[dict]:
    """_yapi.json → [{anahtar, ad, a, b}] (yalnız dönem gibi duran albümler; ortadaki %80 aralık)."""
    out = []
    for k, v in (yapi or {}).items():
        if not isinstance(v, dict) or not k.startswith("y-"):
            continue
        ds = sorted(str(t)[:10] for t in (v.get("tarih") or {}).values() if t and _TARIH.match(str(t)[:10]))
        if len(ds) < 5:
            continue
        n = len(ds)
        a, b = ds[int(n * 0.1)], ds[min(n - 1, int(n * 0.9))]
        if (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days > EN_UZUN_GUN:
            continue
        out.append({"anahtar": k, "ad": str(v.get("baslik") or k[2:]), "a": a, "b": b})
    return kisa_adlar(out)


def kisa_adlar(D: list[dict]) -> list[dict]:
    """'15 · BÜ 1. sınıf · Boğaziçi'nde ilk yıl' → 'BÜ 1. sınıf' (sıra no'su ve açıklama bantta yer kaplar).
    Kısa ad iki albümde aynıysa açıklamanın ilk sözü eklenir: 'Zağanos · ilk robot'."""
    def parca(ad: str) -> list[str]:
        P = [x.strip() for x in ad.split("·") if x.strip()]
        return P[1:] if len(P) > 1 and P[0].isdigit() else P
    kisa = [parca(p["ad"]) or [p["ad"]] for p in D]
    say: dict[str, int] = {}
    for P in kisa:
        say[P[0]] = say.get(P[0], 0) + 1
    for p, P in zip(D, kisa):
        ek = re.split(r"[:,]", P[1])[0].strip() if say[P[0]] > 1 and len(P) > 1 else ""
        p["ad"] = f"{P[0]} · {ek}" if ek else P[0]
    return D


def _sirala(D: list[dict]) -> list[dict]:
    """Sıra: verilmişse o; yoksa uzunluğa göre. Aynı sırada çakışan kısa dönem öbür sıraya geçer (yer varsa)."""
    D = sorted(D, key=lambda p: (p["a"], p["b"]))
    for p in D:
        if p.get("sira") not in (0, 1):
            p["sira"] = 0 if (dt.date.fromisoformat(p["b"]) - dt.date.fromisoformat(p["a"])).days >= UZUN_DONEM_GUN else 1
    son = {0: "", 1: ""}
    for p in D:
        s = p["sira"]
        if p["a"] <= son[s] and p["a"] > son[1 - s]:
            p["sira"] = s = 1 - s
        son[s] = max(son[s], p["b"])
    return D


def sentetik(ilk: str, son: str) -> list[dict]:
    """Örnek veri: okul yılları (Eylül–Haziran) + her yaz kısa bir gezi. Gerçek kayıt yok."""
    a, b = dt.date.fromisoformat(ilk).year, dt.date.fromisoformat(son).year
    out = []
    for y in range(a, b + 1):
        out.append({"ad": f"{y}–{y + 1} okul yılı", "a": f"{y}-09-15", "b": f"{y + 1}-06-12", "sira": 0})
        out.append({"ad": "Yaz gezisi", "a": f"{y}-07-08", "b": f"{y}-07-19", "sira": 1})
        if y % 2 == 0:
            out.append({"ad": "Robotik sezonu", "a": f"{y}-01-07", "b": f"{y}-04-20", "sira": 1})
    return [p for p in out if p["b"] >= ilk and p["a"] <= son]


def donemler(store, sentetik_mi: bool) -> list[dict]:
    from cfv import db
    from cfv_site.data import saglik_basligi
    m = store.meta()
    if sentetik_mi:
        return _sirala(sentetik(m["first"] or "2020-01-01", m["last"] or "2020-12-31"))
    yapi_yol = db.data_dir() / "processed" / "instagram-v4" / "_yapi.json"
    imza = _imza(yapi_yol, duzeltme_yolu())
    if _onb.get("imza") == imza:
        return _onb["veri"]
    try:
        yapi = json.loads(yapi_yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        yapi = {}
    try:
        duz = json.loads(duzeltme_yolu().read_text(encoding="utf-8"))
        if not isinstance(duz, dict):
            duz = {}
    except (OSError, ValueError):
        duz = {}
    gizle, adlar = set(map(str, duz.get("gizle") or [])), duz.get("ad") or {}
    D = []
    for p in albumlerden(yapi):
        if p["anahtar"] in gizle or p["ad"] in gizle or str(adlar.get(p["anahtar"], "")) in gizle:
            continue
        D.append({"ad": str(adlar.get(p["anahtar"], p["ad"])), "a": p["a"], "b": p["b"]})
    for p in duz.get("ekle") or []:
        if (isinstance(p, dict) and _TARIH.match(str(p.get("a", ""))) and _TARIH.match(str(p.get("b", "")))
                and p.get("ad") and str(p["ad"]) not in gizle):
            D.append({"ad": str(p["ad"]), "a": p["a"], "b": max(p["a"], p["b"]), "elle": True,
                      **({"sira": p["sira"]} if p.get("sira") in (0, 1) else {})})
    D = _sirala([{**p, "ad": p["ad"][:40]} for p in D if not saglik_basligi(p["ad"])])
    D.sort(key=lambda p: (bool(p.get("elle")), p["a"]))   # çizim sırası: eklenenler (okul dönemleri) en üstte
    D = [{k: v for k, v in p.items() if k != "elle"} for p in D]
    _onb.update(imza=imza, veri=D)
    return D


# ------------------------------------------------------------------------------- okul dönemi tespiti
SERI_EN_AZ, SERI_HAFTA = 4, (4, 18)        # ders serisi: ≥ 4 tekrar, 4–18 hafta (süresiz tekrarlar elenir)
SERI_YOGUNLUK = 0.6                         # tekrar / hafta
DERS_SAAT = (8, 19)                         # yerel başlangıç saati
HAFTA_GUN, BOSLUK_HAFTA, DONEM_HAFTA = 2, 2, 5   # etkin hafta ≥ 2 okul günü; ≤ 2 haftalık boşluk birleşir; ≥ 5 hafta


def ders_gunleri(olaylar: list[tuple[str, str, str]]) -> set[dt.date]:
    """[(başlık, yerel tarih, yerel saat 'HH')] → ders serilerinin gerçekleştiği günler. Başlık yalnız gruplamada."""
    seri: dict[tuple, list[dt.date]] = {}
    for t, d, hh in olaylar:
        if not t or not _TARIH.match(d or "") or str(t).lstrip().startswith("[wt]"):
            continue
        g = dt.date.fromisoformat(d)
        if g.weekday() >= 5 or not (DERS_SAAT[0] <= int(hh) <= DERS_SAAT[1]):
            continue
        seri.setdefault((str(t).strip().lower(), g.weekday(), hh), []).append(g)
    out: set[dt.date] = set()
    for ds in seri.values():
        ds = sorted(set(ds))
        hafta = (ds[-1] - ds[0]).days // 7 + 1
        if len(ds) >= SERI_EN_AZ and SERI_HAFTA[0] <= hafta <= SERI_HAFTA[1] and len(ds) / hafta >= SERI_YOGUNLUK:
            out.update(ds)
    return out


def sezon(g: dt.date) -> str:
    """Akademik dilim: Eylül–Ocak Güz (Ocak bir önceki yılın Güzü), Şubat–Haziran Bahar, Temmuz–Ağustos Yaz."""
    if g.month >= 9:
        return f"{g.year} Güz"
    if g.month == 1:
        return f"{g.year - 1} Güz"
    return f"{g.year} Bahar" if g.month <= 6 else f"{g.year} Yaz"


def okul_tespit(ders: set[dt.date], okul: set[dt.date]) -> list[dict]:
    """Okul günleri (ders ∪ OKUL konumu) → etkin haftalar (≥ 2 gün) → ≤ 2 hafta boşlukla kümeler → akademik dilim
    sınırında bölünür → ≥ 5 hafta süren parçalar [{ad, a, b, sira: 0}]."""
    gun = ders | okul
    hafta: dict[dt.date, set[dt.date]] = {}
    for g in gun:
        hafta.setdefault(g - dt.timedelta(days=g.weekday()), set()).add(g)
    etkin = sorted(h for h, gs in hafta.items() if len(gs) >= HAFTA_GUN)
    kume: list[list[dt.date]] = []
    for h in etkin:
        if kume and (h - kume[-1][-1]).days // 7 - 1 <= BOSLUK_HAFTA:
            kume[-1].append(h)
        else:
            kume.append([h])
    out = []
    for k in kume:
        parca: dict[str, list[dt.date]] = {}
        for g in sorted(g for h in k for g in hafta[h]):
            parca.setdefault(sezon(g), []).append(g)
        for ad, gs in parca.items():
            if (gs[-1] - gs[0]).days // 7 + 1 < DONEM_HAFTA:
                continue
            if any(p["ad"] == ad for p in out):
                ad += " (2)"
            out.append({"ad": ad, "a": gs[0].isoformat(), "b": gs[-1].isoformat(), "sira": 0})
    return out


def _album_ayni(ad: str, basliklar: list[str]) -> bool:
    """'2026 Güz' için başlığında hem 'güz' hem '2026' geçen albüm varsa öneri gereksiz."""
    yil, mev = ad.split()[0], ad.split()[1].lower()
    return any(mev in b.lower() and yil in b for b in basliklar)


def oner(kuru: bool = False) -> list[dict]:
    """Gerçek veriden okul dönemlerini çıkar, düzeltme dosyasına yaz (kuru: yazma). Dönen liste = yazılanlar."""
    import sqlite3
    from cfv import db
    from cfv_site import seritler
    yol = db.data_dir() / "processed" / "cfv.sqlite"
    c = sqlite3.connect(f"file:{yol}?mode=ro", uri=True)
    try:
        olaylar = []
        for t, s in c.execute("SELECT title, start_utc FROM event WHERE kind = 'calendar' AND start_utc IS NOT NULL"):
            try:
                y = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")) + dt.timedelta(hours=3)
            except ValueError:
                continue
            olaylar.append((t, y.date().isoformat(), f"{y.hour:02d}"))
    finally:
        c.close()
    okul = {dt.date.fromisoformat(r["tarih"]) for r in seritler._tsv(seritler._yollar()[3], ("tarih", "karar"))
            if _TARIH.match(r["tarih"] or "") and seritler.YER.get((r["karar"] or "").strip()) == "okul"}
    try:
        yapi = json.loads((db.data_dir() / "processed" / "instagram-v4" / "_yapi.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        yapi = {}
    basliklar = [p["ad"] for p in albumlerden(yapi)]
    D = [p for p in okul_tespit(ders_gunleri(olaylar), okul) if not _album_ayni(p["ad"], basliklar)]
    return D if kuru else ekle_yaz(D)


def ekle_yaz(D: list[dict]) -> list[dict]:
    """Önerileri düzeltme dosyasının "ekle" listesine yaz: önceki okul-tespit girdilerinin yerine, elle eklenenler ve
    diğer anahtarlar korunur, "gizle"deki adlar yazılmaz. Atomik, 600. Bozuk dosyada hata (üzerine yazılmaz)."""
    p = duzeltme_yolu()
    try:
        duz = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(duz, dict):
            raise ValueError("düzeltme dosyası nesne değil")
    except FileNotFoundError:
        duz = {}
    gizle = set(map(str, duz.get("gizle") or []))
    eski = [x for x in duz.get("ekle") or [] if not (isinstance(x, dict) and x.get("kaynak") == "okul-tespit")]
    yeni = [{**x, "kaynak": "okul-tespit"} for x in D if x["ad"] not in gizle]
    duz["ekle"] = eski + yeni
    duz.setdefault("gizle", sorted(gizle))
    gecici = p.with_name(p.name + ".yeni")
    gecici.write_text(json.dumps(duz, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.chmod(gecici, 0o600)
    os.replace(gecici, p)
    return yeni


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="okul dönemi önerisi → donemler.json ekle")
    ap.add_argument("komut", choices=["oner"])
    ap.add_argument("--kuru", action="store_true", help="dosyaya yazma, yalnız say")
    a = ap.parse_args(argv)
    D = oner(a.kuru)
    print(json.dumps({"donem": len(D), "kuru": a.kuru}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
