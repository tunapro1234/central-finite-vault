"""Gece tahmin dondurma: bugünün (05:45'te koşar) verim tahminini üretip /srv/cfv/tahmin/donmus/<gün>.json'a yazar.

    python -m cfv_site.tahmin_dondur [--hedef 2026-12-05] [--donmus DIR] [--calisma DIR]

Sıra (hiçbir paylaşılan dosyanın üstüne yazılmaz; ara çıktılar --calisma dizinine gider):
  1. verim.py   (/srv/cfv/verim, ana venv)    OUT → <calisma>/verim     dünü kapatan gunluk-verim.tsv + saat-profili.tsv
  2. model.py   (/srv/cfv/tahmin, kendi venv) iki kez: ağırlıksız (<calisma>/tahmin-duz) ve zaman ağırlıklı
                (<calisma>/tahmin-agirlikli; sample_weight = 0.5 ** (gün_farkı / 21), Tuna isteği 2026-12-04).
                VERIM/PROFIL → 1. adımın çıktısı. Her hedef için CV MAE'si düşük olan koşunun tahmini seçilir.
  3. BİRİNCİL tahmin = son 7 geçerli günün ortalaması (yoksa dün, o da yoksa son gözlem); aralık son7'nin zaman
     sıralı CV kalıntılarından. LightGBM (ağırlıksız + ağırlıklı) aynı dosyaya "golge" olarak yazılır. Gece deneyi
     (2026-12-03, deney/sonuc/tablolar.txt): hiçbir sabah modeli son7'yi anlamlı geçmedi, LightGBM dağılmada
     anlamlı kötü. Geçiş (SURUM 4, server-cfv kararı 2026-12-04): CV günlerine DEĞİL, taze ileriye dönük kümeye
     bakılır (aşağıda 3b, TabPFN ile aynı küme ve ölçüt); CV kümesi deney gecelerinde 79 kez görüldü.
  3b. (SURUM 4, deney2 RAPOR.md) TabPFN kalıntı ikinci gölge: tabpfn_golge.py TabPFN venv'inde ayrı süreç
     (CFV_TABPFN_PY; süreç çıkınca GPU bırakılır), "golge"."tabpfn"ye yazılır. Geçiş (LightGBM ve TabPFN, ayrı ayrı)
     YALNIZ taze ileriye dönük kümede (deney2/test_gunleri.json "ileriye_donuk": 2026-12-04'ten, yöntem başına ilk
     TAZE_GUN geçerli gün dolana kadar, ≈2027-02-03): o günlerin DONMUŞ gölge tahmini ile donmuş son7 tabanı
     gerçekle karşılaştırılır; TAZE_GUN gün VE fark aralığı üst sınırı < 0 → o hedefte birincil o yöntem (ikisi
     birden geçerse farkı küçük olan). Her değerlendirme ortak LOOKS-canli.jsonl'a bir bakış satırı yazar (kume,
     yöntem, hedef, n, toplam bakış); küme aşınırsa görünür. TabPFN düşerse dondurma sürer ("golge_uyarilar", çıkış 2).
  3c. (8 Ara, cfv-main) Sağlık gölgesi: model.py üçüncü kez CFV_TAHMIN_SAGLIK=1 ile (<calisma>/tahmin-saglik): dünün
     kcal/denge/protein/adım/kafein/takviye özellikleri eklenir. "golge"."saglik"e yalnız nokta + CV MAE + sağlık SHAP
     payı yazılır; geçişe GİRMEZ, gelecek/gidis okumaz, TabPFN birincil koşunun ozellikler.tsv'sini okur. Düşerse
     dondurma sürer ("saglik_uyari", çıkış kodu değişmez).
  4. sonuc + panel ekleri → donmus/<gün>.json, O_EXCL ile (dosya varsa DOKUNMAZ), salt okunur (0400).
Panel ekleri, donmuş dosyayı kendi kendine yeter kılar: birincilin CV hataları, geçmiş günlerin odak toplamı,
saat profili.
Bu gece için misafir bloğu varsayılmaz ("misafir_blok": null). Hedef günün yeri model.py'de EV varsayılır.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
SURUM = 4                            # 3: birincil son7 + golge LightGBM + gecis; 4: + golge TabPFN, taze küme, LOOKS
TAZE_GUN = 60                        # geçiş: taze kümede en az bu kadar gün (deney2 RAPOR.md §4)
TAZE_VARSAYILAN = ("2026-12-04", None, TAZE_GUN)   # test_gunleri.json okunamazsa (aynı değerler)
GOLGELER = {"lightgbm": "lightgbm_golge", "tabpfn": "B4_tabpfn_kalinti"}     # yöntem → LOOKS adı
YARI_OMUR = 21.0                     # gün; geçmişe azalan ağırlık (yarı ömür 3 hafta)
HEDEFLER = ("odak_dk", "net_aktif_dk", "dagilma_payi")
KISA = {"odak_dk": "odak", "net_aktif_dk": "aktif", "dagilma_payi": "dagilma"}     # yarin_ozellik son7_*/dun_*
# betiği dosyasına dokunmadan yükleyip yamalayan koşucu (hedef venv'de çalışır)
KOSUCU = Path(__file__).with_name("model_kosucu.py")


def ortam(ad: str, varsayilan: str) -> Path:
    return Path(os.environ.get(ad, varsayilan))


def calistir(python: Path, betik: Path, yamalar: dict[str, Path], argv: list[str], zaman_asimi: int,
              yari_omur: float = 0.0, ek_ortam: dict[str, str] | None = None) -> None:
    yam = json.dumps({k: str(v) for k, v in yamalar.items()})
    r = subprocess.run([str(python), str(KOSUCU), str(betik), yam, str(yari_omur), *argv],
                       capture_output=True, text=True, timeout=zaman_asimi,
                       env={**os.environ, **ek_ortam} if ek_ortam else None)
    if r.stderr.strip():
        print(f"[{betik.name}] {r.stderr.strip()[-1500:]}", file=sys.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"{betik.name} çıkış kodu {r.returncode}")


def _tsv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    lines = p.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def _sayi(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def nicelik(xs: list[float], q: float) -> float:
    """numpy.quantile (doğrusal) ile aynı."""
    s = sorted(xs)
    i = q * (len(s) - 1)
    k = int(i)
    return s[k] + (s[min(k + 1, len(s) - 1)] - s[k]) * (i - k)


def blok_bootstrap_ort(x: list[float], B: int = 4000, blok: int = 5, seed: int = 11) -> tuple[float, float]:
    """Ortalamanın %95 hareketli blok-bootstrap aralığı (deney/ortak.py ci_fark ile aynı kurgu, saf Python)."""
    n = len(x)
    if n < 2:
        return (float("nan"), float("nan"))
    b = min(blok, n)
    k = -(-n // b)
    rng = random.Random(seed)
    ort = []
    for _ in range(B):
        top = 0.0
        say = 0
        for _ in range(k):
            j = rng.randrange(0, n - b + 1)
            for t in range(j, j + b):
                if say == n:
                    break
                top += x[t]
                say += 1
        ort.append(top / n)
    return (nicelik(ort, 0.025), nicelik(ort, 0.975))


def cv_satirlari(tahmin: Path, h: str) -> list[dict]:
    """cv-<hedef>.tsv: zaman sıralı CV günleri (tarih, gercek, model, son7, dun, ...) sayıya çevrilmiş."""
    out = []
    for r in _tsv(tahmin / f"cv-{h}.tsv"):
        g = _sayi(r.get("gercek"))
        if g is None:
            continue
        out.append({"tarih": r["tarih"], "gercek": g, "model": _sayi(r.get("model")), "son7": _sayi(r.get("son7")),
                    "dun": _sayi(r.get("dun"))})
    return out


def son_gozlem(tahmin: Path, h: str, hedef: str) -> float | None:
    """ozellikler.tsv'de hedef günden önceki en son gözlenmiş değer (son yedek)."""
    son = None
    for r in _tsv(tahmin / "ozellikler.tsv"):
        v = _sayi(r.get(h))
        if v is not None and r["tarih"] < hedef:
            son = v
    return son


def taze_kume(p: Path | None = None) -> tuple[str, str | None, int]:
    """deney2/test_gunleri.json → ileriye dönük (taze) küme (bas, son | None, n_hedef); skorlamadan önce sabitlendi.
    son None = yöntem başına ilk n_hedef geçerli gün dolana kadar (2026-12-04 notu: 59 günlük küme n≥60'ı imkânsız
    kılıyordu)."""
    p = p or ortam("CFV_TAZE_KUME", "/srv/cfv/tahmin/deney2/test_gunleri.json")
    try:
        k = json.loads(p.read_text())["ileriye_donuk"]
        return k["bas"], k.get("son"), int(k.get("n_hedef") or TAZE_GUN)
    except (OSError, ValueError, KeyError, TypeError):
        return TAZE_VARSAYILAN


def kume_adi(kume: tuple) -> str:
    return f"ileriye_donuk {kume[0]}..{kume[1] or f'n{kume[2]}'}"


def _donmus_nokta(d: dict, yontem: str, h: str) -> tuple[float | None, float | None]:
    """Donmuş dosyadan (gölge noktası, son7 tabanı). Her sürümde gölge ayrı saklanır (birincil olsa bile):
    LightGBM golge.secilen (eski 4 Ara biçiminde hedefler), TabPFN golge.tabpfn. Taban: TabPFN kaydındaki taban,
    yoksa birincil son7/dün/son gözlem noktası, yoksa yarin_ozellik son7."""
    g = d.get("golge") or {}
    tp = ((g.get("tabpfn") or {}).get("hedefler") or {}).get(h) or {}
    if yontem == "tabpfn":
        nokta = tp.get("nokta")
    elif d.get("birincil"):
        nokta = ((g.get("secilen") or {}).get(h) or {}).get("nokta")
    else:                                               # eski biçim (4 Ara): birincil LightGBM
        nokta = ((d.get("hedefler") or {}).get(h) or {}).get("nokta")
    taban = _sayi(tp.get("taban"))
    if taban is None and ((d.get("birincil") or {}).get("yontem") or {}).get(h) in ("son7", "dun", "son_gozlem"):
        taban = _sayi(((d.get("hedefler") or {}).get(h) or {}).get("nokta"))
    if taban is None:
        taban = _sayi((d.get("yarin_ozellik") or {}).get(f"son7_{KISA[h]}"))
    return _sayi(nokta), taban


def taze_ciftler(donmus: Path, tahmin: Path, hedef: str, h: str, kume: tuple, yontem: str = "tabpfn") -> list[dict]:
    """Taze kümedeki, hedeften önceki günler: donmuş gölge noktası + donmuş son7 tabanı + gerçek (bu gecenin
    ozellikler.tsv'si). Yalnız donmuş tahmin kullanılır: geriye dönük yeniden tahmin yok. Küme sonu yoksa
    tarih sırasıyla ilk n_hedef geçerli gün (küme o noktada kapanır)."""
    bas, son, n_hedef = (tuple(kume) + (None, TAZE_GUN))[:3]
    gercek = {r["tarih"]: _sayi(r.get(h)) for r in _tsv(tahmin / "ozellikler.tsv")}
    out = []
    for f in sorted(donmus.glob("????-??-??.json")):
        g = f.stem
        if g < bas or (son and g > son) or g >= hedef or gercek.get(g) is None:
            continue
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        nokta, taban = _donmus_nokta(d, yontem, h)
        if nokta is None or taban is None:
            continue
        out.append({"tarih": g, "gercek": gercek[g], "golge": nokta, "son7": taban})
        if not son and len(out) >= n_hedef:
            break
    return out


def taze_gecis(ciftler: list[dict], n_gun: int = TAZE_GUN) -> dict:
    """fark_i = |gölge − gerçek| − |son7 − gerçek| (taze küme, donmuş tahminler); üst sınır < 0 VE n ≥ n_gun."""
    fark = [abs(c["golge"] - c["gercek"]) - abs(c["son7"] - c["gercek"]) for c in ciftler]
    if not fark:
        return {"n": 0, "gerekli_n": n_gun, "fark": None, "aralik_95": None, "gecer": False}
    a, b = blok_bootstrap_ort(fark)
    return {"n": len(fark), "gerekli_n": n_gun, "fark": round(sum(fark) / len(fark), 4),
            "aralik_95": [round(a, 4), round(b, 4)] if math.isfinite(b) else None,
            "gecer": len(fark) >= n_gun and math.isfinite(b) and b < 0}


def bakis_yaz(p: Path, kume: str, yontem: str, hedef_h: str, gun: str, g: dict, simdi: dt.datetime) -> int:
    """LOOKS sayacı: geçiş değerlendirmesi bir test kümesine bakıştır. Satır ekler, (kume, yöntem, hedef) için
    toplam bakış sayısını döner. Kilitli ekleme; eski satırlara dokunulmaz."""
    import fcntl
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        onceki = 0
        for ln in f:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            onceki += (r.get("kume"), r.get("yontem"), r.get("hedef")) == (kume, yontem, hedef_h)
        toplam = onceki + 1
        f.write(json.dumps({"zaman": simdi.isoformat(timespec="seconds"), "dondurulan_gun": gun, "kume": kume,
                            "yontem": yontem, "hedef": hedef_h, "n": g.get("n"), "fark": g.get("fark"),
                            "aralik_95": g.get("aralik_95"), "gecer": g.get("gecer"), "bakis": toplam},
                           ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return toplam


def son7_birincil(d: dict, tahmin: Path, h: str) -> dict:
    """Hedef h için birincil tahmin: son7 (yoksa dün, yoksa son gözlem); aralık son7'nin CV kalıntılarından."""
    yo = d.get("yarin_ozellik") or {}
    k = KISA[h]
    adaylar = (("son7", _sayi(yo.get(f"son7_{k}"))), ("dun", _sayi(yo.get(f"dun_{k}"))),
               ("son_gozlem", son_gozlem(tahmin, h, d["hedef"])))
    yontem, nokta = next(((a, v) for a, v in adaylar if v is not None), ("yok", None))
    cv = cv_satirlari(tahmin, h)
    res = [r["gercek"] - r["son7"] for r in cv if r["son7"] is not None]
    lg = d["hedefler"][h]
    b = {"yontem": yontem, "nokta": nokta, "kalinti_n": len(res),
         "mae": lg.get("mae"), "mae_son15": lg.get("mae_son15"), "cv_gun": lg.get("cv_gun"),
         "taban_yarin": lg.get("taban_yarin")}
    if nokta is not None and len(res) >= 5:
        alt = 0.0 if h == "dagilma_payi" else (0.0 if nokta >= 0 else None)
        for ad, (q1, q2) in (("cv_aralik_10_90", (0.1, 0.9)), ("cv_aralik_25_75", (0.25, 0.75))):
            ar = [nokta + nicelik(res, q1), nokta + nicelik(res, q2)]
            if alt is not None:
                ar[0] = max(ar[0], alt)
            b[ad] = ar
    return b


def tabpfn_birincil(b: dict, t: dict) -> dict:
    """Son7 birincilini TabPFN noktasına taşı: aralıklar son7 CV kalıntısından, yeni noktaya kaydırılır."""
    x = dict(b, yontem="tabpfn_kalinti", taban_son7=b.get("nokta"), nokta=t["nokta"])
    kay = t["nokta"] - (b.get("nokta") or t["nokta"])
    for ad in ("cv_aralik_10_90", "cv_aralik_25_75"):
        if b.get(ad):
            x[ad] = [max(0.0, b[ad][0] + kay), b[ad][1] + kay]
    return x


def _gecmez(n_gun: int = TAZE_GUN) -> dict:
    return {"n": 0, "gerekli_n": n_gun, "fark": None, "aralik_95": None, "gecer": False}


def birincil_yap(d: dict, golge_kaynak: Path, tabpfn: dict | None = None, taze_tp: dict | None = None,
                 taze_lg: dict | None = None) -> dict:
    """d (birleştirilmiş LightGBM sonucu) → birincil son7 hedefleri + "golge" + "gecis" (LightGBM, taze küme) +
    "gecis_tabpfn" + "birincil". Bir hedefte taze küme ölçütünü geçen gölge o hedefin birincili olur; ikisi birden
    geçerse taze kümedeki farkı küçük olan. Değerlendirme verilmezse geçiş yok."""
    d = json.loads(json.dumps(d))
    lg = d["hedefler"]
    th = (tabpfn or {}).get("hedefler") or {}
    taze_tp, taze_lg = taze_tp or {}, taze_lg or {}
    yeni, yontem, gc = {}, {}, {}
    for h in HEDEFLER:
        gc[h] = taze_lg.get(h) or _gecmez()
        tp = th.get(h) or {}
        t_ok = bool((taze_tp.get(h) or {}).get("gecer")) and _sayi(tp.get("nokta")) is not None
        l_ok = bool(gc[h].get("gecer"))
        if t_ok and l_ok:
            t_ok = taze_tp[h]["fark"] <= gc[h]["fark"]
            l_ok = not t_ok
        if t_ok:
            b = son7_birincil(d, golge_kaynak, h)
            yeni[h] = tabpfn_birincil(b, tp) if b["nokta"] is not None else dict(lg[h], yontem="lightgbm_yedek")
        elif l_ok:
            yeni[h] = dict(lg[h], yontem="lightgbm")
        else:
            yeni[h] = son7_birincil(d, golge_kaynak, h)
            if yeni[h]["nokta"] is None:            # hiç taban yok (veri boş): LightGBM'e düş, uyar
                yeni[h] = dict(lg[h], yontem="lightgbm_yedek")
                d.setdefault("uyarilar", []).append(f"{h}: son7/dün/son gözlem yok, birincil LightGBM")
        yontem[h] = yeni[h]["yontem"]
    d["golge"] = {"aciklama": "LightGBM ve TabPFN kalıntı, birincil değil; geçiş ölçütü sağlanınca birincil olur",
                  "secilen": lg, "secim": (d.get("agirlik") or {}).get("secim"), "tabpfn": tabpfn}
    d["hedefler"] = yeni
    d["gecis"] = gc
    d["gecis_tabpfn"] = {h: taze_tp.get(h) or _gecmez() for h in HEDEFLER}
    d["birincil"] = {"yontem": yontem, "taze_gun": TAZE_GUN,
                     "gerekce": "gece deneyleri 2026-12-03/04: hiçbir sabah modeli son7'yi anlamlı geçmedi; "
                                "geçiş (LightGBM ve TabPFN) yalnız taze ileriye dönük kümede, donmuş tahminlerle"}
    return d


def ekler(tahmin: Path, verim: Path, birincil: str = "model") -> dict:
    """Panelin gün boyunca kullandığı, dondurma anındaki yardımcı veriler (yalnız sayı).
    cv_odak = [tarih, gerçek, birincil tahmin] (birincil son7 ise son7 sütunu): gerçek − tahmin = birincilin hatası."""
    sut = "son7" if birincil in ("son7", "dun", "son_gozlem") else "model"
    cv = [[r["tarih"], round(r["gercek"], 1), round(r[sut], 1)]
          for r in cv_satirlari(tahmin, "odak_dk") if r[sut] is not None]
    gec = [[r["tarih"], round(float(r["odak_dk"]), 1)]
           for r in _tsv(tahmin / "ozellikler.tsv") if r.get("odak_dk") not in (None, "", "nan")]
    pro = [[r["yer"], int(r["saat"]), float(r["odak_dk_ort"])] for r in _tsv(verim / "saat-profili.tsv")]
    return {"cv_odak": cv, "gecmis_odak": gec, "saat_profili": pro}


def birlestir(duz: dict, agir: dict | None) -> tuple[dict, dict[str, str]]:
    """Her hedef için CV MAE'si (tüm CV günleri, model) düşük olan koşunun sonucunu al. Dönüş: (sonuç, seçim)."""
    d = json.loads(json.dumps(duz))
    secim = {h: "duz" for h in HEDEFLER}
    bilgi = {"yari_omur_gun": YARI_OMUR, "secim": secim, "mae": {}, "mae_son15": {}}
    for h in HEDEFLER:
        md = duz["hedefler"][h]["mae"]["model"]
        bilgi["mae"][h] = {"duz": md}
        bilgi["mae_son15"][h] = {"duz": duz["hedefler"][h]["mae_son15"]["model"]}
        if agir is None:
            continue
        ma = agir["hedefler"][h]["mae"]["model"]
        bilgi["mae"][h]["agirlikli"] = ma
        bilgi["mae_son15"][h]["agirlikli"] = agir["hedefler"][h]["mae_son15"]["model"]
        if ma < md:
            d["hedefler"][h] = agir["hedefler"][h]
            secim[h] = "agirlikli"
    d["agirlik"] = bilgi
    return d, secim


def dondur(d: dict, ek: dict, hedef: str, donmus: Path, simdi: dt.datetime) -> Path | None:
    """donmus/<hedef>.json'ı yalnız YOKSA yaz. Varsa None (üstüne yazma yok)."""
    d = json.loads(json.dumps(d))
    if d.get("hedef") != hedef:
        raise RuntimeError(f"sonuc.json hedefi {d.get('hedef')} != {hedef}")
    d["misafir_blok"] = None
    uyari = list(d.get("uyarilar") or [])
    if not (d.get("meta") or {}).get("takvim_etkinlik", 1):
        uyari.append("takvim okunamadı (takvim özellikleri boş)")
    if uyari:
        d["uyarilar"] = uyari
    d["dondurma"] = {"surum": SURUM, "zaman": simdi.isoformat(timespec="minutes"),
                     "kaynak": "cfv_site.tahmin_dondur", "yer_varsayim": "EV"}
    d["panel"] = ek
    donmus.mkdir(parents=True, exist_ok=True)
    hedef_p = donmus / f"{hedef}.json"
    veri = json.dumps(d, ensure_ascii=False, indent=1).encode()
    try:
        fd = os.open(hedef_p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    except FileExistsError:
        return None
    try:
        os.write(fd, veri)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        hedef_p.unlink(missing_ok=True)       # yarım dosya kalmasın (yalnız kendi az önce açtığımız)
        raise
    os.close(fd)
    return hedef_p


SAGLIK_OZ = ("dun_kcal", "dun_denge", "dun_protein", "dun_adim", "dun_kafein_mg", "dun_takviye_")


def saglik_ozeti(s: dict) -> dict:
    """model.py (CFV_TAHMIN_SAGLIK=1) sonucu → yalnız kıyas için gereken: nokta, CV MAE (model/son7), sağlık özelliklerinin
    SHAP payı. Özellik değerleri (yarin_ozellik) kopyalanmaz."""
    oz = [o for o in s.get("ozellikler", []) if o.startswith(SAGLIK_OZ)]
    H = {}
    for h, x in (s.get("hedefler") or {}).items():
        H[h] = {"nokta": x.get("nokta"), "cv_aralik_10_90": x.get("cv_aralik_10_90"), "cv_gun": x.get("cv_gun"),
                "mae": {k: (x.get("mae") or {}).get(k) for k in ("model", "son7")},
                "mae_son15": {k: (x.get("mae_son15") or {}).get(k) for k in ("model", "son7")},
                "saglik_shap": [[k, v] for k, v in (x.get("shap_ort_abs") or []) if k in oz]}
    return {"aciklama": "LightGBM + dünün sağlık özellikleri; yalnız kıyas, birincil olamaz, Bugün okumaz",
            "ozellikler": oz, "egitim_gun": s.get("egitim_gun"), "hedefler": H}


def saglik_golgesi(tpy: Path, tahmin_kok: Path, cs: Path, girdi: dict, hedef: str) -> tuple[dict | None, str | None]:
    """Üçüncü model.py koşusu (CFV_TAHMIN_SAGLIK=1). Düşerse dondurma sürer, birincil ve diğer gölgeler etkilenmez."""
    try:
        if cs.exists():
            shutil.rmtree(cs)
        cs.mkdir(parents=True)
        calistir(tpy, tahmin_kok / "model.py", {"OUT": cs, **girdi}, ["--hedef", hedef], 1800,
                 ek_ortam={"CFV_TAHMIN_SAGLIK": "1", "CFV_DATA": str(ortam("CFV_DATA", "/mnt/depo1/cfv/data"))})
        return saglik_ozeti(json.loads((cs / "sonuc.json").read_text())), None
    except Exception as ex:
        print(f"sağlık gölgesi koşmadı: {ex}", file=sys.stderr)
        return None, f"sağlık gölgesi koşmadı ({str(ex)[:200]})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hedef", default=None, help="varsayılan: bugün (Europe/Istanbul)")
    ap.add_argument("--donmus", default=None)
    ap.add_argument("--calisma", default=None)
    a = ap.parse_args(argv)
    os.umask(0o077)                       # ara çıktılar da kişisel veri: yalnız root
    simdi = dt.datetime.now(TZ)
    hedef = a.hedef or simdi.date().isoformat()
    tahmin_kok = ortam("CFV_TAHMIN", "/srv/cfv/tahmin")
    verim_kok = ortam("CFV_VERIM", "/srv/cfv/verim")
    donmus = Path(a.donmus) if a.donmus else tahmin_kok / "donmus"
    calisma = Path(a.calisma) if a.calisma else ortam("CFV_DONDUR_CALISMA", "/srv/cfv/site/gece")

    if (donmus / f"{hedef}.json").exists():
        print(f"{hedef}: zaten dondurulmuş, dokunulmadı")
        return 0
    cv, ct, ca = calisma / "verim", calisma / "tahmin-duz", calisma / "tahmin-agirlikli"
    for p in (cv, ct, ca):
        if p.exists():
            shutil.rmtree(p)          # yalnız kendi çalışma dizinimiz
        p.mkdir(parents=True)
    for c in (".bp_status.json", ".bp_archive.json"):     # bp okunamazsa verim.py önbelleğe düşer
        if (verim_kok / c).exists():
            shutil.copy2(verim_kok / c, cv / c)

    calistir(ortam("CFV_VERIM_PY", "/srv/central-finite-vault/.venv/bin/python"), verim_kok / "verim.py",
             {"OUT": cv}, [], 900)
    tpy = ortam("CFV_TAHMIN_PY", str(tahmin_kok / ".venv/bin/python"))
    girdi = {"VERIM": cv / "gunluk-verim.tsv", "PROFIL": cv / "saat-profili.tsv"}
    calistir(tpy, tahmin_kok / "model.py", {"OUT": ct, **girdi}, ["--hedef", hedef], 1800)
    duz = json.loads((ct / "sonuc.json").read_text())
    try:
        calistir(tpy, tahmin_kok / "model.py", {"OUT": ca, **girdi}, ["--hedef", hedef], 1800, yari_omur=YARI_OMUR)
        agir = json.loads((ca / "sonuc.json").read_text())
    except Exception as ex:                # ağırlıklı koşu düşerse ağırlıksızla devam (uyarı JSON'da)
        print(f"ağırlıklı koşu başarısız: {ex}", file=sys.stderr)
        agir = None
    saglik, sg_uyari = saglik_golgesi(tpy, tahmin_kok, calisma / "tahmin-saglik", girdi, hedef)
    d, secim = birlestir(duz, agir)
    if agir is None:
        d.setdefault("uyarilar", []).append("ağırlıklı model koşmadı; yalnız ağırlıksız")
    kaynak = ca if secim["odak_dk"] == "agirlikli" else ct
    # TabPFN kalıntı gölgesi (ayrı süreç, kendi venv'i); düşerse dondurma sürer
    tabpfn, tp_uyari = None, None
    tp_py = ortam("CFV_TABPFN_PY", str(tahmin_kok / "deney2/.venv/bin/python"))
    if tp_py.exists():
        try:
            cik = calisma / "tabpfn.json"
            cik.unlink(missing_ok=True)
            r = subprocess.run(["nice", "-n", "19", str(tp_py), str(Path(__file__).with_name("tabpfn_golge.py")),
                                str(kaynak / "ozellikler.tsv"), str(ortam("CFV_UYKU", "/srv/cfv/uyku") / "uyku.tsv"),
                                hedef, str(cik)], capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                raise RuntimeError(f"çıkış {r.returncode}: {r.stderr.strip()[-300:]}")
            tabpfn = json.loads(cik.read_text())
        except Exception as ex:
            tp_uyari = f"TabPFN gölgesi koşmadı ({str(ex)[:200]})"
    else:
        tp_uyari = f"TabPFN venv yok ({tp_py})"
    kume = taze_kume()
    looks = ortam("CFV_LOOKS", str(donmus / "LOOKS-canli.jsonl"))     # ortak sayaç (iki gölge, aynı küme)
    taze = {"lightgbm": {}, "tabpfn": {}}
    for y, T in taze.items():
        for hh in HEDEFLER:
            T[hh] = taze_gecis(taze_ciftler(donmus, kaynak, hedef, hh, kume, y), kume[2])
            T[hh]["kume"] = list(kume)
            T[hh]["bakis"] = bakis_yaz(looks, kume_adi(kume), GOLGELER[y], hh, hedef, T[hh], simdi)
    d = birincil_yap(d, kaynak, tabpfn, taze["tabpfn"], taze["lightgbm"])
    if tp_uyari:                           # birincili etkilemez: panelin "eksik girdi" uyarısına girmez
        d["golge_uyarilar"] = [tp_uyari]
    d["golge"]["duz"] = duz["hedefler"]
    d["golge"]["agirlikli"] = agir["hedefler"] if agir else None
    d["golge"]["saglik"] = saglik          # geçişe girmez; gelecek/gidis (Bugün) okumaz
    if sg_uyari:
        d["saglik_uyari"] = sg_uyari          # çıkış kodunu etkilemez
    p = dondur(d, ekler(kaynak, cv, d["birincil"]["yontem"]["odak_dk"]), hedef, donmus, simdi)
    if p is None:
        print(f"{hedef}: bu arada biri dondurmuş, dokunulmadı")
        return 0
    d = json.loads(p.read_text())
    h = d["hedefler"]
    for u in d.get("uyarilar", []) + d.get("golge_uyarilar", []):
        print(f"UYARI: {u}", file=sys.stderr)
    print(f"birincil: {d['birincil']['yontem']} · gölge LightGBM seçimi: {secim} (yarı ömür {YARI_OMUR:.0f} gün)")
    for hh, g in d["gecis"].items():
        print(f"LightGBM taze {hh}: n={g['n']}/{g['gerekli_n']} fark={g['fark']} aralık={g['aralik_95']} → {g['gecer']}"
              f" (bakış {g.get('bakis')})")
    for hh, g in (d.get("gecis_tabpfn") or {}).items():
        print(f"TabPFN taze {hh}: n={g['n']}/{g['gerekli_n']} fark={g['fark']} aralık={g['aralik_95']} → {g['gecer']}"
              f" (bakış {g.get('bakis')})")
    print(f"{hedef}: donduruldu → {p} (odak {h['odak_dk']['nokta']:.0f} dk, aktif {h['net_aktif_dk']['nokta']:.0f} dk, "
          f"dağılma %{100 * h['dagilma_payi']['nokta']:.0f})")
    return 2 if d.get("uyarilar") or d.get("golge_uyarilar") else 0   # dosya yazıldı ama eksikle: "failed" görünsün


if __name__ == "__main__":
    raise SystemExit(main())
