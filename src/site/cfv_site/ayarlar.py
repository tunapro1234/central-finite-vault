"""Ayarlar (/ayarlar) — sadelik RAPOR §4. Saf modül: şema, temizleme, ekle-yalnız okuma/yazma.

Yer: /var/lib/cfv-site/ayarlar.jsonl (CFV_SITE_AYARLAR ile değişir; sentetik kipte kayit.kok(True) altında, gerçek
ayarla karışmaz). Her satır tam bir sürüm {"ts", "ayarlar": {...}}; son geçerli satır kullanılır, hiçbir satır silinmez.
Dosya yoksa ya da satır bozuksa varsayılan (= bugünkü kod sabitleri) döner: sayfa hiç açılmasa da davranış aynı.

Hedefler veri klasöründeki data/config/hedefler.json'da (hakem de okur); servis oraya yazmaz. Değişiklik isteği
ayarlar-istek.jsonl'e eklenir {"ts", "hedef": olcu, "deger": x}; gece işi `python -m cfv_site.ayarlar uygula` ile
hedefler.json'a uygular ve {"ts", "islendi": <istek ts>, "sonuc"} satırı ekler. Site ile hakem hep aynı hedefi görür.

Gün kapanışı yalnız ekran kipini (sabahın başladığı saat) etkiler; veri hattının gün sınırına dokunmaz.
Serbest metin alanı yok: her değer şemadan geçer.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

# anahtar → (tür, seçenekler | (alt, üst, adım), varsayılan)
SEMA: dict[str, tuple] = {
    "yogunluk": ("secim", ("rahat", "siki"), "rahat"),
    "bugun_satir": ("coklu", ("dun", "hafta", "model", "ders"), ("dun", "hafta", "model", "ders")),
    "tahmin_oyunu": ("secim", ("her_gun", "pazartesi", "kapali"), "her_gun"),
    "aksam_soru": ("anahtar", None, True),                 # akşam kapanışındaki kısa sorular
    "gunu_anlat": ("anahtar", None, True),                 # "Günü anlat" düğmesi + sayfası
    "gun_kapanis": ("saat", (0.0, 6.0, 0.5), 4.0),
    "ogle_bas": ("saat", (10.0, 14.0, 0.25), 11.5),
    "ogle_bit": ("saat", (12.0, 17.0, 0.25), 15.0),
    "mola_hedef": ("dk", (20, 90, 5), 40),
    "plan_gecikme": ("dk", (5, 60, 5), 15),                # oneri.PLAN_GECIKME_DK
    "odak_isler": ("coklu", ("gelistirme", "agent", "terminal", "cad-3d", "belge", "ai", "planlama", "video-ders",
                             "iletisim", "toplanti", "video"),
                   ("gelistirme", "agent", "terminal", "cad-3d", "belge", "ai", "planlama", "video-ders")),
    "daginik_esik": ("dk", (4, 20, 1), 8),                 # oneri.KURAL4_EN_AZ: son 20 dk'nın en az bu kadarı dağınık
    "mola_bildirim": ("anahtar", None, True),
    "mola_bildirim_dk": ("dk", (20, 120, 5), 45),
    "bildirim_gunluk": ("adet", (1, 5, 1), 3),             # bildirim.GUNLUK_EN_COK
    "sessiz_bas": ("saat", (19.0, 24.0, 0.25), 23.5),
    "sessiz_bit": ("saat", (4.0, 10.0, 0.25), 6.5),
    "saglik_sekme": ("anahtar", None, True),
    "hafta_hedef": ("olculer", 5, ()),                     # Hafta'da görünen hedefler (boş = hedefler.json'daki ilk 5)
}
VARSAYILAN = {k: (list(v[2]) if isinstance(v[2], tuple) else v[2]) for k, v in SEMA.items()}
# hedef değer kutusu: hakem ölçü türü → (alt, üst, adım)
HEDEF_ARALIK = {"sa": (0.0, 60.0, 0.5), "pay": (0.0, 1.0, 0.01), "gun": (0.0, 7.0, 1.0), "dkgun": (0.0, 600.0, 5.0),
                "adet": (0.0, 100.0, 1.0)}
_kilit = threading.Lock()
_onbellek: dict = {}


def yol(sentetik: bool, ad: str = "ayarlar.jsonl") -> Path:
    if sentetik:
        from cfv_site import kayit
        return kayit.kok(True) / ad
    kok = Path(os.environ.get("CFV_SITE_AYARLAR", "/var/lib/cfv-site"))
    return kok / ad


def _deger(k: str, v):
    """Tek değer → şemaya uygun değer; uymazsa ValueError."""
    tur, s, _ = SEMA[k]
    if tur == "anahtar":
        if not isinstance(v, bool):
            raise ValueError(k)
        return v
    if tur == "secim":
        if v not in s:
            raise ValueError(k)
        return v
    if tur == "coklu":
        if not isinstance(v, (list, tuple)) or any(x not in s for x in v):
            raise ValueError(k)
        return [x for x in s if x in v]                     # şema sırası, tekrar yok
    if tur == "olculer":                                    # hakem ölçü adları, seçim sırası korunur, sağlık yok
        from cfv import hakem
        if not isinstance(v, (list, tuple)) or len(v) > s:
            raise ValueError(k)
        out = []
        for x in v:
            if not isinstance(x, str) or x not in hakem.OLCULER or x in hakem.SAGLIK_OLCU:
                raise ValueError(k)
            if x not in out:
                out.append(x)
        return out
    lo, hi, adim = s
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(k)
    x = round(round(float(v) / adim) * adim, 4)
    if not lo <= x <= hi:
        raise ValueError(k)
    return int(x) if tur in ("dk", "adet") else x


def temizle(d: dict, taban: dict | None = None) -> dict:
    """Beyaz liste: bilinmeyen anahtar atılır, geçersiz değer ValueError. Sonuç tam sürüm (taban + d)."""
    out = dict(taban or VARSAYILAN)
    for k, v in (d or {}).items():
        if k in SEMA:
            out[k] = _deger(k, v)
    if out["ogle_bas"] >= out["ogle_bit"]:
        raise ValueError("ogle")
    return out


def _satirlar(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for s in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(s))
        except ValueError:
            continue
    return out


def oku_ayrintili(sentetik: bool) -> tuple[dict, float | None, bool]:
    """(ayarlar, son değişiklik ts, bozuk mu). Bozuk son satır atlanır, bir önceki geçerli sürüm kullanılır."""
    p = yol(sentetik)
    try:
        st = p.stat()
        imza = (str(p), st.st_mtime_ns, st.st_size)          # ekle-yalnız: her yazım boyutu büyütür
    except OSError:
        return dict(VARSAYILAN), None, False
    with _kilit:
        if _onbellek.get(sentetik, (None,))[0] == imza:
            return _onbellek[sentetik][1]
    bozuk = False
    sonuc = (dict(VARSAYILAN), None, False)
    ham = p.read_text(encoding="utf-8").splitlines()
    for s in reversed(ham):
        try:
            r = json.loads(s)
            a = temizle(r["ayarlar"])
            sonuc = (a, float(r["ts"]), bozuk)
            break
        except (ValueError, KeyError, TypeError):
            bozuk = True
    if bozuk and sonuc[1] is None:
        sonuc = (dict(VARSAYILAN), None, True)
    with _kilit:
        _onbellek[sentetik] = (imza, sonuc)
    return sonuc


def oku(sentetik: bool) -> dict:
    return dict(oku_ayrintili(sentetik)[0])


def _ekle(p: Path, kayit: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with _kilit, p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(kayit, ensure_ascii=False, separators=(",", ":")) + "\n")


def yaz(d: dict, sentetik: bool, ts: float | None = None) -> dict:
    """d'deki anahtarları geçerli sürümün üstüne yazar, TAM sürümü ekler. Değişmediyse satır eklenmez."""
    simdi = oku(sentetik)
    yeni = temizle(d, simdi)
    if yeni != simdi or not yol(sentetik).is_file():
        _ekle(yol(sentetik), {"ts": round(ts or time.time(), 1), "ayarlar": yeni})
    return yeni


def varsayilana(anahtar: str, sentetik: bool, ts: float | None = None) -> dict:
    if anahtar not in SEMA:
        raise ValueError(anahtar)
    return yaz({anahtar: VARSAYILAN[anahtar]}, sentetik, ts)


# ------------------------------------------------------------------------------------------- hedef istekleri
def hedef_istek(olcu: str, deger, tanimlar: list[dict], sentetik: bool, ts: float | None = None) -> dict:
    """tanimlar: sağlık dışı hedef tanımları (ozet.hedef_tanimlari). Ölçü listede değilse ValueError."""
    from cfv import hakem
    h = next((x for x in tanimlar if x["olcu"] == olcu), None)
    if not h or olcu in hakem.SAGLIK_OLCU or h.get("saglik"):
        raise ValueError("hedef")
    tur = hakem.OLCULER.get(olcu, ("", "sa", False))[1]
    lo, hi, adim = HEDEF_ARALIK.get(tur, (0.0, 100.0, 1.0))
    if isinstance(deger, bool) or not isinstance(deger, (int, float)):
        raise ValueError("deger")
    x = round(round(float(deger) / adim) * adim, 4)
    if not lo <= x <= hi:
        raise ValueError("deger")
    r = {"ts": round(ts or time.time(), 1), "hedef": olcu, "deger": x}
    _ekle(yol(sentetik, "ayarlar-istek.jsonl"), r)
    return r


def bekleyen_istekler(sentetik: bool) -> dict[str, dict]:
    """Ölçü → işlenmemiş son istek (gece işi henüz uygulamadı)."""
    S = _satirlar(yol(sentetik, "ayarlar-istek.jsonl"))
    islendi = {s.get("islendi") for s in S if "islendi" in s}
    out: dict[str, dict] = {}
    for s in S:
        if "hedef" in s and s.get("ts") not in islendi:
            out[s["hedef"]] = s
        elif "hedef" in s:
            out.pop(s["hedef"], None)
    return out


def uygula(hedef_yolu: Path, istek_yolu: Path, kuru: bool = False, ts: float | None = None) -> list[dict]:
    """Gece işi: bekleyen istekleri hedefler.json'a uygular (atomik yazım; önceki dosya hedefler.json.<ts>.onceki olarak kalır) ve her
    istek için islendi satırı ekler. Bilinmeyen ölçü 'reddedildi'. Dönüş: işlenen satırlar."""
    S = [s for s in _satirlar(istek_yolu) if isinstance(s, dict)]
    islendi = {s.get("islendi") for s in S if "islendi" in s}
    bekleyen = [s for s in S if "hedef" in s and s.get("ts") not in islendi]
    if not bekleyen:
        return []
    ham = json.loads(hedef_yolu.read_text(encoding="utf-8"))
    liste = ham if isinstance(ham, list) else ham.get("hedefler", [])
    sonuc = []
    for s in bekleyen:                                   # bozuk istek zinciri durdurmaz: 'reddedildi', çıkış kodu 0
        d = s.get("deger")
        gecerli = (isinstance(s.get("hedef"), str) and isinstance(d, (int, float)) and not isinstance(d, bool)
                   and d == d and 0 <= d <= 1000)
        h = next((x for x in liste if isinstance(x, dict) and x.get("olcu") == s["hedef"] and not x.get("saglik")),
                 None) if gecerli else None
        if h is None:
            sonuc.append({"ts": round(ts or time.time(), 1), "islendi": s["ts"], "sonuc": "reddedildi"})
            continue
        h["hedef"] = s["deger"]
        sonuc.append({"ts": round(ts or time.time(), 1), "islendi": s["ts"], "sonuc": "uygulandi"})
    if kuru:
        return sonuc
    if any(x["sonuc"] == "uygulandi" for x in sonuc):
        yedek = hedef_yolu.with_name(f"{hedef_yolu.name}.{int(ts or time.time())}.onceki")   # her gece ayrı, silinmez
        yedek.write_text(hedef_yolu.read_text(encoding="utf-8"), encoding="utf-8")
        gecici = hedef_yolu.with_suffix(hedef_yolu.suffix + ".yeni")
        gecici.write_text(json.dumps(ham, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(gecici, hedef_yolu)
    for x in sonuc:
        _ekle(istek_yolu, x)
    return sonuc


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m cfv_site.ayarlar", description="Ayarlar gece işi")
    ap.add_argument("komut", choices=("uygula",))
    ap.add_argument("--hedefler", help="hedefler.json (varsayılan $CFV_DATA/config/hedefler.json)")
    ap.add_argument("--istek", help="ayarlar-istek.jsonl (varsayılan /var/lib/cfv-site/ayarlar-istek.jsonl)")
    ap.add_argument("--kuru", action="store_true", help="dosyalara yazma, yalnız ne yapılacağını bas")
    a = ap.parse_args(argv)
    if a.hedefler:
        hp = Path(a.hedefler)
    else:
        from cfv import db
        hp = db.data_dir() / "config" / "hedefler.json"
    ip = Path(a.istek) if a.istek else yol(False, "ayarlar-istek.jsonl")
    print(json.dumps(uygula(hp, ip, kuru=a.kuru), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
