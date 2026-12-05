"""Gelecek paneli — "Bugün: model vs ben" (statik sayfa üreteci; JS yok, dosya.tunapro.xyz sandbox'ında çalışır).

    PYTHONPATH=src/site .venv/bin/python -m cfv_site.gelecek [--gun 2026-12-04] [--cikti x.html] [--simdi HH:MM]

Girdi (hepsi salt okunur):
  dondurulmuş tahmin   $CFV_TAHMIN/donmus/<gün>.json (değiştirilmez)
  gerçekleşen          $CFV_AKTIVITE (laptop worktrack activity.jsonl, 15 dk'da bir gelir)
  saat profili         $CFV_VERIM/saat-profili.tsv (geçmiş EV/OKUL günlerinin saatlik ortalaması)
  geçmiş günler        $CFV_TAHMIN/ozellikler.tsv (modelin hedef değerleri) + processed/worktrack/odak_bloklari.tsv
  model hatası         $CFV_TAHMIN/cv-odak_dk.tsv (zaman sıralı CV: gerçek − model)
Odak/aktif/dağıtıcı tanımları cfv.worktrack_analiz'den import edilir (kopya yok).
Çıktıda pencere başlığı, mesaj ya da kişi adı YOK: yalnız sayılar ve kategori dışı özetler.
"""

from __future__ import annotations

import argparse
import base64
import bisect
import datetime as dt
import html
import json
import os
import sys
from pathlib import Path

from cfv import db
from cfv import worktrack_analiz as wa
from cfv.sources import worktrack as wt
from cfv.timeutil import DEFAULT_TZ

STIL = Path(__file__).parent / "gelecek_stil"
FONT = Path(__file__).parent / "static" / "font"          # latin + latin-ext (ğ Ğ ş Ş İ latin-ext'te)
TOKENS = Path(__file__).parent / "static" / "tokens.css"  # @font-face unicode-range'lerinin tek kaynağı
AKSAM_SAAT = 22                  # bu saatten sonra günün sonucu tek cümleyle yazılır
GECMIS_GUN = 60
X0, X1 = 6, 24                   # grafik saat aralığı
MISAFIR_VARSAYILAN = (10.5, 16.5)  # tahmindeki "PC başında değil" bloğu (cerci_blok_payi varsa)
GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def tahmin_dir() -> Path:
    return Path(os.environ.get("CFV_TAHMIN", "/srv/cfv/tahmin"))


def verim_dir() -> Path:
    return Path(os.environ.get("CFV_VERIM", "/srv/cfv/verim"))


def aktivite_path() -> Path:
    return Path(os.environ.get("CFV_AKTIVITE", "/srv/worktrack/data/tunarch/activity.jsonl"))


# ------------------------------------------------------------------------------------------- tahmin
def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def tahmin_oku(p: Path) -> dict:
    """Dondurulmuş JSON → panelin kullandığı aralıklar.
    Eski biçim (4 Ara, "birincil" yok): birincil LightGBM; "dürüst" aralık = [son 7 gün tabanı, model noktası].
    Yeni biçim (surum 3): birincil son7 (yedek dün → son gözlem); iç bant %25–75, dış bant %10–90 son7 CV kalıntısından;
    LightGBM "golge"de. Misafir bloğu varsa hepsinden o bloğun payı (cerci_blok_payi) düşülür (SONUC.md'deki hesap).
    Gece dondurması "misafir_blok": null yazar (blok yok); anahtar hiç yoksa (4 Ara elle dondurulan) eski varsayım."""
    d = json.loads(p.read_text())
    h, yo = d["hedefler"], d["yarin_ozellik"]
    if "misafir_blok" in d:
        misafir = tuple(d["misafir_blok"]) if d["misafir_blok"] else None
    else:
        misafir = MISAFIR_VARSAYILAN if d.get("cerci_blok_payi") else None
    c = (d.get("cerci_blok_payi") or {}) if misafir else {}
    ko, ka, kd = 1 - c.get("odak", 0), 1 - c.get("aktif", 0), 1 - c.get("dag", 0)
    dag_k = kd / ka if ka else 1.0
    son7 = _f(yo.get("son7_odak"))
    T = {
        "gun": d["hedef"], "uretim": d.get("uretim", ""), "egitim_gun": d.get("egitim_gun"),
        "yer": "OKUL" if yo.get("yer_okul") else "EV",
        "misafir": misafir,
        "panel": d.get("panel") or {},
        "uyarilar": d.get("uyarilar") or [],
        "dogruluk": dogruluk_notu(d),
    }
    bir = d.get("birincil")
    lg_ham = ((((d.get("golge") or {}).get("secilen") or {}).get("odak_dk") or {}).get("nokta") if bir
              else h["odak_dk"]["nokta"])
    T["ham"] = {"birincil": h["odak_dk"]["nokta"], "son7": son7, "lightgbm": lg_ham, "ko": ko}
    if not bir:                                   # eski biçim: birincil LightGBM
        T.update({
            "yeni": False, "ad": "Model",
            "odak": sorted([yo["son7_odak"] * ko, h["odak_dk"]["nokta"] * ko]),
            "aktif": sorted([yo["son7_aktif"] * ka, h["net_aktif_dk"]["nokta"] * ka]),
            "dag": sorted([yo["son7_dagilma"] * dag_k, h["dagilma_payi"]["nokta"] * dag_k]),
            "model_odak": h["odak_dk"]["nokta"],
            "kiyas": [("Model (LightGBM)", h["odak_dk"]["nokta"] * ko, "birincil", "model"),
                      ("Son 7 gün", son7 * ko if son7 is not None else None, "taban", "son 7 gün")],
        })
        T["nokta"] = sum(T["odak"]) / 2
        return T
    # yeni biçim: birincil (son7 ya da geçişten sonra LightGBM) + gölge
    def bant(hh, k, ad="cv_aralik_25_75"):
        x = h[hh]
        a = x.get(ad) or [x["nokta"], x["nokta"]]
        return sorted([a[0] * k, a[1] * k])
    yontem = (bir.get("yontem") or {}).get("odak_dk", "son7")
    g = d.get("golge") or {}
    lg = ((g.get("secilen") or {}).get("odak_dk") or {}).get("nokta")
    nokta = h["odak_dk"]["nokta"] * ko
    ADLAR = {"son7": "Son 7 gün", "dun": "Dün", "son_gozlem": "Son gözlem"}
    ad = {"tabpfn_kalinti": "TabPFN"}.get(yontem) or ADLAR.get(yontem, "LightGBM")
    kiyas = [(ad + " (birincil)", nokta, "birincil", ad.lower() if yontem in ADLAR else ad)]
    if yontem not in ("lightgbm", "lightgbm_yedek") and lg is not None:
        kiyas.append(("LightGBM (gölge)", lg * ko, "golge", "LightGBM"))
    elif son7 is not None:
        kiyas.append(("Son 7 gün", son7 * ko, "taban", "son 7 gün"))
    tp = _f(((((g.get("tabpfn") or {}).get("hedefler") or {}).get("odak_dk")) or {}).get("nokta"))
    if yontem != "tabpfn_kalinti" and tp is not None:          # SURUM 4: ikinci gölge
        kiyas.append(("TabPFN (gölge)", tp * ko, "golge", "TabPFN"))
    T.update({
        "yeni": True, "ad": "Tahmin", "yontem": yontem,
        "odak": bant("odak_dk", ko), "dis": bant("odak_dk", ko, "cv_aralik_10_90"),
        "aktif": bant("net_aktif_dk", ka), "dag": bant("dagilma_payi", dag_k),
        "nokta": nokta, "model_odak": lg,
        "kiyas": kiyas,
    })
    return T


def dogruluk_notu(d: dict) -> str | None:
    """Odak tahmininin dürüst karnesi: model ile "son 7 günün ortalaması" tabanının zaman sıralı CV hatası (MAE, dk/gün).
    Fark %5'ten azsa "başabaş"; son 15 gün ayrıca yazılır (yakın dönemde taban önde olabilir)."""
    h = (d.get("hedefler") or {}).get("odak_dk") or {}
    mae, m15 = h.get("mae") or {}, h.get("mae_son15") or {}
    m, t = mae.get("model"), mae.get("son7")
    if m is None or t is None or t <= 0:
        return None
    gc = (d.get("gecis") or {}).get("odak_dk")
    if d.get("birincil") and gc:
        bir = (d["birincil"].get("yontem") or {}).get("odak_dk")
        ar = gc.get("aralik_95")
        ar_s = f" [{ar[0]:+.0f}, {ar[1]:+.0f}]" if ar else ""
        if bir in ("lightgbm", "lightgbm_yedek"):
            bas = "Birincil tahmin LightGBM (geçiş ölçütünü geçti)."
        elif bir == "tabpfn_kalinti":
            bas = "Birincil tahmin TabPFN (geçiş ölçütünü geçti)."
        else:
            bas = "Birincil tahmin son 7 günün ortalaması; LightGBM gölgede."
        if "kume" in gc:                                # SURUM 4: geçiş taze ileriye dönük kümede (donmuş tahminler)
            taze = (f"taze kümede henüz gün yok" if not gc.get("n") or gc.get("fark") is None else
                    f"taze kümede LightGBM − son7 farkı {gc['fark']:+.0f} dk{ar_s}, {gc['n']} gün")
            return (f"{bas} Geçmiş hata: LightGBM {m:.0f}, son 7 gün {t:.0f} dk/gün. Geçiş yalnız 4 Ara'dan beri "
                    f"donmuş tahminlerle: {taze}; {gc['gerekli_n']} günde üst sınır 0'ın altında olmalı.")
        if gc.get("fark") is None:
            return f"{bas} Geçmiş hata: LightGBM {m:.0f}, son 7 gün {t:.0f} dk/gün."
        return (f"{bas} Geçmiş hata: LightGBM {m:.0f}, son 7 gün {t:.0f} dk/gün. LightGBM − son7 farkı "
                f"{gc['fark']:+.0f} dk{ar_s}, {gc['n']} gün; geçiş için {gc['gerekli_n']} günde üst sınır 0'ın altında olmalı.")
    fark = (t - m) / t
    hukum = ("başabaş" if abs(fark) < 0.05 else f"model %{fark * 100:.0f} daha iyi" if fark > 0
             else f"taban %{-fark * 100:.0f} daha iyi")
    ag = d.get("agirlik") or {}
    yontem = ""
    if ag:
        yontem = (" Model zaman ağırlıklı (yarı ömür {:.0f} gün)." if (ag.get("secim") or {}).get("odak_dk") == "agirlikli"
                  else " Model ağırlıksız (ağırlıklı koşu daha kötüydü).").format(ag.get("yari_omur_gun") or 21)
    s15 = ""
    if m15.get("model") is not None and m15.get("son7") is not None:
        s15 = f" Son 15 günde model {m15['model']:.0f}, taban {m15['son7']:.0f} dk."
    return (f"Dürüst not: odak tahmininin geçmiş hatası ortalama {m:.0f} dk/gün, \"son 7 günün ortalaması\" "
            f"{t:.0f} dk/gün; {hukum}.{s15}{yontem}")


def _tsv(p: Path) -> list[dict]:
    lines = p.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def profil(p: Path | list, yer: str, misafir: tuple[float, float] | None) -> list[float]:
    """Gün içi birikimli odak payı F[k] (k = 0..24, saat başları; F[24] = 1). Misafir bloğunda PC yok sayılır.
    p: saat-profili.tsv ya da donmuş dosyadaki [[yer, saat, odak_dk_ort], ...]."""
    w = [0.0] * 24
    satir = p if isinstance(p, list) else [(r["yer"], r["saat"], r["odak_dk_ort"]) for r in _tsv(p)]
    for y, sa, od in satir:
        if y == yer:
            w[int(sa)] = float(od)
    if misafir:
        a, b = misafir
        for hh in range(24):
            w[hh] *= 1 - max(0.0, min(hh + 1, b) - max(hh, a))
    tot = sum(w) or 1.0
    F = [0.0]
    for hh in range(24):
        F.append(F[-1] + w[hh] / tot)
    return F


def at(F: list[float], t: float) -> float:
    """Eşit aralıklı birikim noktalarından (0..24 saat; 25 nokta = saatlik, 97 = çeyrek) doğrusal ara değer."""
    n = len(F) - 1
    u = min(max(t, 0.0), 24.0) * n / 24
    k = min(int(u), n - 1)
    return F[k] + (F[k + 1] - F[k]) * (u - k)


def hatalar(p: Path) -> list[float]:
    return [float(r["gercek"]) - float(r["model"]) for r in _tsv(p)]


def yuzdelik(orneklem: list[float], x: float) -> float:
    if not orneklem:
        return float("nan")
    s = sorted(orneklem)
    lo, hi = bisect.bisect_left(s, x), bisect.bisect_right(s, x)
    return (lo + hi) / 2 / len(s)


def nicelik(orneklem: list[float], q: float) -> float:
    s = sorted(orneklem)
    i = q * (len(s) - 1)
    k = int(i)
    return s[k] + (s[min(k + 1, len(s) - 1)] - s[k]) * (i - k)


# ------------------------------------------------------------------------------------------- gerçekleşen
def bugun_satirlari(p: Path, gun: dt.date, kuyruk: int = 4 << 20, onceki: int = 0) -> list[dict]:
    """activity.jsonl'den yalnız günün (ve gece yarısını aşan önceki) satırları; onceki > 0 ise o kadar gün öncesinden
    başlayarak (son 7 günün saat profili için). Önce dosyanın sonuna bakar."""
    t1 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp() + 24 * 3600
    t0 = t1 - 30 * 3600 - onceki * 86400
    size = p.stat().st_size
    with p.open("rb") as fh:
        fh.seek(max(0, size - kuyruk))
        data = fh.read()
    lines = data.split(b"\n")
    if size > kuyruk:
        lines = lines[1:]  # yarım satır
        try:
            if json.loads(lines[0])["start"] > t0:
                return bugun_satirlari(p, gun, kuyruk * 4, onceki) if kuyruk < size else []
        except (ValueError, KeyError, IndexError):
            pass
    out = []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
            s = float(r["start"])
        except (ValueError, KeyError, TypeError):
            continue
        if t0 <= s < t1:
            out.append(r)
    out.sort(key=lambda r: float(r["start"]))
    return out


KOVA = 900  # sn; gerçekleşen eğri çeyrek saatlik (96 kova)


def _kovala(arr: list[float], d0: float, s: float, e: float, dk: float):
    """[s, e) aralığına düşen dk'yı günün çeyrek kovalarına süreyle orantılı dağıt."""
    span = e - s
    if span <= 0:
        return
    for q in range(max(0, int((s - d0) // KOVA)), min(len(arr), int((e - d0) // KOVA) + 1)):
        ov = wa._overlap(s, e, d0 + q * KOVA, d0 + (q + 1) * KOVA)
        if ov:
            arr[q] += dk * ov / span


def gerceklesen(rows: list[dict], gun: dt.date, cat) -> dict:
    """Çeyrek saat başına (96) odak / net aktif / dağıtıcı dakikası + son veri anı (yerel saat, ondalık).
    Gün sınırı yerel gece yarısı (DST yok: Europe/Istanbul sabit +03)."""
    n = 86400 // KOVA
    odak, aktif, dag = [0.0] * n, [0.0] * n, [0.0] * n
    d0 = dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp()
    son = None
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        k = cat(r.get("class"), r.get("title"))
        if e - s <= wt.LONG_ROW:  # net aktif: 1 saatten uzun tek pencere hariç
            _kovala(aktif, d0, s, e, (e - s) / 60)
        if k in wa.DAGITICI:
            _kovala(dag, d0, s, e, (e - s) / 60)
        if s < d0 + 86400 and e > d0:
            son = max(son or 0, min(e, d0 + 86400))
    for b in wa.focus_blocks(rows, cat):
        if wa._local(b["start"]).date() == gun:
            _kovala(odak, d0, b["start"], b["end"], b["active"] / 60)
    return {"odak": odak, "aktif": aktif, "dag": dag,
            "son": (son - d0) / 3600 if son else None}


# ------------------------------------------------------------------------------------------- gün içi güncelleme
GUN_ICI = (12, 16)       # saat c'de: bilinen odak + son 7 geçerli günün c..23 saatlerindeki ortalaması
GECERLI_DK = 60          # model.py KISMI_DK: net aktifi bundan az gün "kısmi", son7'ye girmez


def odak_bloklari(rows: list[dict], cat) -> list[tuple[float, float, float]]:
    """(başla, bitir, oran): blok aktif süresi blok boyunca düzgün yayılır (deney/veri.py BLOKLAR ile aynı)."""
    rows = sorted(rows, key=lambda r: float(r["start"]))      # focus_blocks zaman sıralı satır bekler
    return [(b["start"], b["end"], b["active"] / (b["end"] - b["start"]))
            for b in wa.focus_blocks(rows, cat) if b["end"] > b["start"]]


def bilinen_odak(bloklar: list[tuple], a: float, b: float, t: float) -> float:
    """[a, b) aralığındaki odak dk, t anında BİLİNDİĞİ kadarıyla: yalnız t'ye kadar 25 dk'yı doldurmuş blokların
    t'den önceki kısmı (deney/veri.py bilinen_odak'ın aynısı; süren ve henüz 25 dk olmamış blok sayılmaz)."""
    b = min(b, t)
    top = 0.0
    for s, e, oran in bloklar:
        if s + wa.ODAK_MIN > t or e <= a or s >= b:
            continue
        top += max(0.0, min(e, b) - max(s, a)) * oran
    return top / 60


def _gun0(gun: dt.date) -> float:
    return dt.datetime.combine(gun, dt.time(), DEFAULT_TZ).timestamp()


def saat_odak(bloklar: list[tuple], gun: dt.date) -> list[float]:
    """Günün 24 saatinin her birindeki odak dk (blok o saatle örtüştüğü kadar)."""
    d0 = _gun0(gun)
    out = [0.0] * 24
    for s, e, oran in bloklar:
        if e <= d0 or s >= d0 + 86400:
            continue
        for hh in range(max(0, int((s - d0) // 3600)), min(24, int((e - d0) // 3600) + 1)):
            out[hh] += wa._overlap(s, e, d0 + hh * 3600, d0 + (hh + 1) * 3600) * oran / 60
    return out


def net_aktif_gun(rows: list[dict], gun: dt.date) -> float:
    """Günün net aktif dk'sı (1 saatten uzun tek pencere hariç) — gunluk-verim.tsv yoksa yedek."""
    d0 = _gun0(gun)
    top = 0.0
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        if e - s <= wt.LONG_ROW:
            top += wa._overlap(s, e, d0, d0 + 86400)
    return top / 60


def gecerli_gunler(rows: list[dict], gunler: list[dt.date], verim_tsv: Path | None = None) -> set[dt.date]:
    """net_aktif_dk ≥ 60 olan günler (model.py/veri.py ile aynı süzgeç). Önce verim'in gunluk-verim.tsv'si."""
    tablo = {}
    if verim_tsv and verim_tsv.is_file():
        for r in _tsv(verim_tsv):
            v = _f(r.get("net_aktif_dk"))
            if v is not None:
                tablo[r["tarih"]] = v
    out = set()
    for g in gunler:
        v = tablo.get(g.isoformat())
        if v is None:
            v = net_aktif_gun(rows, g)
        if v >= GECERLI_DK:
            out.add(g)
    return out


def son7_saat(bloklar: list[tuple], gun: dt.date, gecerli: set[dt.date]) -> list[float] | None:
    """Son 7 takvim gününden geçerli olanların saat başı odak ortalaması (veri.py son7_saat_odak)."""
    gecmis = [gun - dt.timedelta(days=k) for k in range(1, 8)]
    gecmis = [g for g in gecmis if g in gecerli]
    if not gecmis:
        return None
    sa = [saat_odak(bloklar, g) for g in gecmis]
    return [sum(x[hh] for x in sa) / len(sa) for hh in range(24)]


def saat_aktif_dag(rows: list[dict], gunler: list[dt.date], cat) -> dict[dt.date, tuple[list[float], list[float]]]:
    """Her gün için 24 saatlik (net aktif dk, dağıtıcı dk); gerceklesen() ile aynı tanım (net aktif: 1 saatten uzun tek
    pencere hariç; dağıtıcı: wa.DAGITICI), tek geçişte."""
    out = {g: ([0.0] * 24, [0.0] * 24) for g in gunler}
    d0s = {g: _gun0(g) for g in gunler}
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        akt = e - s <= wt.LONG_ROW
        dag = cat(r.get("class"), r.get("title")) in wa.DAGITICI
        if not (akt or dag):
            continue
        for g, d0 in d0s.items():
            if e <= d0 or s >= d0 + 86400:
                continue
            A, D = out[g]
            for hh in range(max(0, int((s - d0) // 3600)), min(24, int((e - d0) // 3600) + 1)):
                ov = wa._overlap(s, e, d0 + hh * 3600, d0 + (hh + 1) * 3600) / 60
                if akt:
                    A[hh] += ov
                if dag:
                    D[hh] += ov
    return out


def son7_aktif_dag(sad: dict, gun: dt.date, gecerli: set[dt.date]) -> dict | None:
    """Son 7 takvim gününden geçerli olanların saat başı net aktif ve dağıtıcı dk ortalaması (son7_saat ile aynı günler)."""
    gs = [g for g in (gun - dt.timedelta(days=k) for k in range(1, 8)) if g in gecerli and g in sad]
    if not gs:
        return None
    return {"aktif": [sum(sad[g][0][hh] for g in gs) / len(gs) for hh in range(24)],
            "dag": [sum(sad[g][1][hh] for g in gs) / len(gs) for hh in range(24)]}


def _misafirsiz(x: list[float], misafir: tuple[float, float] | None) -> list[float]:
    if not misafir:
        return x
    a, b = misafir
    return [v * (1 - max(0.0, min(hh + 1, b) - max(hh, a))) for hh, v in enumerate(x)]


def gun_ici(bloklar: list[tuple], s7: list[float] | None, gun: dt.date, t: float, son: float | None,
            misafir: tuple[float, float] | None = None, s7_ad: dict | None = None,
            bugun_ad: tuple[list[float], list[float]] | None = None) -> list[dict]:
    """Saat c (12, 16) geçtiyse güncellenmiş günlük tahmin = bilinen_odak(00:00, c, c) + Σ s7[c:].
    Net aktif ve dağılma payı da aynı basit tavanla (deney2 RAPOR.md §4.3; öğrenilmiş sapma YOK):
      aktif = bugün [0, c) net aktif + son7 [c, 24) aktif ortalaması
      dağılma = (bugün [0, c) dağıtıcı + son7 [c, 24) dağıtıcı) / aktif
    c'ye kadarki veri gelmemişse (laptop senkronu 15 dk) yarım saat beklenir. Misafir bloğu varsa o saatlerin
    son7 payı sıfırlanır (profil() ile aynı varsayım)."""
    if s7 is None:
        return []
    s7 = _misafirsiz(s7, misafir)
    if s7_ad:
        s7_ad = {k: _misafirsiz(v, misafir) for k, v in s7_ad.items()}
    d0 = _gun0(gun)
    out = []
    for c in GUN_ICI:
        if t < c or (t < c + 0.5 and (son is None or son < c)):
            continue
        bil = bilinen_odak(bloklar, d0, d0 + c * 3600, d0 + c * 3600)
        kalan = sum(s7[c:])
        x = {"saat": c, "bilinen": bil, "kalan": kalan, "tahmin": bil + kalan}
        if s7_ad and bugun_ad:
            a0, g0 = sum(bugun_ad[0][:c]), sum(bugun_ad[1][:c])
            a1, g1 = sum(s7_ad["aktif"][c:]), sum(s7_ad["dag"][c:])
            x.update({"aktif_bilinen": a0, "aktif_kalan": a1, "aktif": a0 + a1,
                      "dagilma": (g0 + g1) / (a0 + a1) if a0 + a1 > 0 else None})
        out.append(x)
    return out


def birikim(saatlik: list[float]) -> list[float]:
    c = [0.0]
    for v in saatlik:
        c.append(c[-1] + v)
    return c


# ------------------------------------------------------------------------------------------- geçmiş
def gecmis(ozellik: Path | list, bloklar: Path, gun: dt.date, n: int = GECMIS_GUN) -> list[dict]:
    """Son n tam günün (bugünden önce) günlük odak toplamı + saat başı birikimli odak eğrisi.
    ozellik: modelin ozellikler.tsv'si ya da donmuş dosyadaki [[tarih, odak_dk], ...]."""
    if isinstance(ozellik, list):
        gunler = [{"tarih": t, "odak_dk": v} for t, v in ozellik]
    else:
        gunler = [r for r in _tsv(ozellik) if r.get("odak_dk") and r["odak_dk"] != "nan"]
    gunler = [r for r in gunler if r["tarih"] < gun.isoformat()][-n:]
    curves = {r["tarih"]: [0.0] * 24 for r in gunler}
    if bloklar.is_file():
        for r in _tsv(bloklar):
            if r.get("tur") != "tespit" or r["gun"] not in curves:
                continue
            a = int(r["basla"][:2]) + int(r["basla"][3:]) / 60
            b = int(r["bitis"][:2]) + int(r["bitis"][3:]) / 60
            if b <= a:
                b = 24.0
            for hh in range(24):
                ov = max(0.0, min(hh + 1, b) - max(hh, a))
                if ov:
                    curves[r["gun"]][hh] += float(r["aktif_dk"]) * ov / (b - a)
    return [{"gun": r["tarih"], "odak": float(r["odak_dk"]), "egri": birikim(curves[r["tarih"]])} for r in gunler]


# ------------------------------------------------------------------------------------------- hesap
def hesapla(T: dict, F: list[float], G: dict, past: list[dict], err: list[float], simdi: float, aksam: bool) -> dict:
    lo, hi = T["odak"]
    mid = T.get("nokta", (lo + hi) / 2)
    orneklem = [max(0.0, mid + e) for e in err]
    c_odak, c_akt, c_dag = birikim(G["odak"]), birikim(G["aktif"]), birikim(G["dag"])
    t = simdi if G["son"] is None else min(simdi, max(G["son"], 0.0))
    if aksam:
        t = 24.0
    odak_now, akt_now, dag_now = at(c_odak, t), at(c_akt, t), at(c_dag, t)
    f = at(F, t)
    pace = [x * f for x in orneklem]
    past_now = [at(p["egri"], t) for p in past]
    past_final = [p["odak"] for p in past]
    best = max(past, key=lambda p: p["odak"]) if past else None
    best_now = max(past, key=lambda p: at(p["egri"], t)) if past else None
    return {
        "t": t, "son": None if G["son"] is None else (G["son"] if aksam else min(G["son"], simdi)),
        "odak": odak_now, "aktif": akt_now, "dag_pay": dag_now / akt_now if akt_now else 0.0,
        "beklenen": (lo * f, hi * f), "f": f,
        "model_yuzdelik": yuzdelik(pace, odak_now) if f >= 0.05 else None,
        "gecmis_yuzdelik_simdi": yuzdelik(past_now, odak_now) if past else None,
        "gecmis_yuzdelik_gun": yuzdelik(past_final, odak_now) if past else None,
        "en_iyi": best and {"gun": best["gun"], "odak": best["odak"]},
        "en_iyi_simdi": best_now and {"gun": best_now["gun"], "odak": at(best_now["egri"], t)},
        "dis_bant": (nicelik(orneklem, 0.1), nicelik(orneklem, 0.9)),
        "egriler": {"odak": c_odak},
    }


# ------------------------------------------------------------------------------------------- sayfa
def _tarih(g: dt.date) -> str:
    return f"{GUNLER[g.weekday()]} {g.day} {AYLAR[g.month - 1]}"


def _hm(t: float) -> str:
    m = int(round(t * 60))
    return f"{m // 60:02d}:{m % 60:02d}"


def _pct(x: float | None) -> str:
    return "–" if x is None else f"%{x * 100:.0f}"


_BIR = {1: "inden", 2: "sinden", 3: "ünden", 4: "ünden", 5: "inden", 6: "sından", 7: "sinden", 8: "inden", 9: "undan"}
_ON = {1: "undan", 2: "sinden", 3: "undan", 4: "ından", 5: "sinden", 6: "ından", 7: "inden", 8: "inden", 9: "ından"}


def pct_ek(x: float) -> str:
    """'%67'sinden' — sayının okunuşuna göre ek (yetmiş yedi → -sinden, kırk → -ından)."""
    n = int(round(x * 100))
    ek = "ından" if n == 0 else "ünden" if n == 100 else _BIR.get(n % 10) or _ON[n // 10 % 10]
    return f"%{n}'{ek}"


def _gun_ad(iso: str) -> str:
    g = dt.date.fromisoformat(iso)
    return f"{g.day} {AYLAR[g.month - 1]}"


def _kiyas_metni(T: dict) -> str:
    """'model 328, son 7 gün 228' (birincil önce)."""
    return ", ".join(f"{k[3]} {k[1]:.0f}" for k in T.get("kiyas", []) if k[1] is not None)


def cumle(T: dict, R: dict, aksam: bool) -> str:
    """Başlık cümlesi: yalnız kullanıcı dili (model adları/karşılaştırmalar "Nasıl hesaplandı?"da)."""
    lo, hi = T["odak"]
    x = R["odak"]
    ad = T.get("ad", "Model")
    if aksam:
        s = f"{ad} {lo:.0f}–{hi:.0f} dk dedi, sen {x:.0f} dk yaptın"
        if R["gecmis_yuzdelik_gun"] is not None:
            s += f": geçmiş günlerin {pct_ek(R['gecmis_yuzdelik_gun'])} iyi"
        if R["en_iyi"] and x > R["en_iyi"]["odak"]:
            s += " — geçmişin en iyi gününü geçtin"
        return s + "."
    if R["f"] < 0.05:
        return f"{ad} bugün için {lo:.0f}–{hi:.0f} dk odak diyor; gün henüz başlamadı."
    a, b = R["beklenen"]
    kim = ad.lower() if ad != "Model" else "model"
    durum = (f"{kim}in üstündesin" if x > b else (f"{kim}in altındasın" if x < a else f"{kim} aralığındasın"))
    return f"{_hm(R['t'])} itibarıyla {x:.0f} dk odak; bu saatte beklenen {a:.0f}–{b:.0f}: {durum}."


def svg_kiyas(T: dict, R: dict, aksam: bool, W: int = 1000, fs: int = 13, cls: str = "", kisa: bool = False) -> str:
    """Tahminler yan yana: her satır bir tahmin (birincil, gölge/taban, 12:00/16:00 güncel), dikey çizgi = gerçek
    (akşam) ya da şimdiye kadarki odak. Akşam sağda hata (tahmin − gerçek)."""
    rows = [(k[3] if kisa else k[0], k[1], k[2]) for k in T.get("kiyas", []) if k[1] is not None]
    rows += [(f"{g['saat']:02d}:00 güncel", g["tahmin"], "gunici") for g in R.get("gun_ici", [])]
    if not rows:
        return ""
    x = R["odak"]
    L = (10.2 if kisa else 15.5) * fs
    Rm = 3.6 * fs if aksam else 1.2 * fs
    satir, ust, alt = 2.3 * fs, 1.9 * fs, 2.0 * fs
    H = ust + satir * len(rows) + alt
    vmax = max([v for _, v, _ in rows] + [x, 100])
    vmax = 100 * (int(vmax // 100) + 1)

    def X(v):
        return L + v / vmax * (W - L - Rm)

    o = [f'<svg class="{cls}" viewBox="0 0 {W} {H:.0f}" role="img" style="font-size:{fs}px" '
         f'aria-label="Günlük odak tahminleri ve gerçek">']
    adim = 100 if vmax <= 500 else 200
    for v in range(0, vmax + 1, adim):
        o.append(f'<line class="grid" x1="{X(v):.1f}" x2="{X(v):.1f}" y1="{ust:.1f}" y2="{H - alt:.1f}"/>'
                 f'<text class="axis" x="{X(v):.1f}" y="{H - 0.5 * fs:.1f}" text-anchor="middle">{v}</text>')
    hatalar_ = [abs(v - x) for _, v, _ in rows]
    for i, (ad, v, rol) in enumerate(rows):
        y = ust + satir * (i + 0.5)
        o.append(f'<text class="kl" x="0" y="{y + 0.35 * fs:.1f}">{html.escape(ad)}</text>'
                 f'<text class="kv" x="{L - 0.9 * fs:.1f}" y="{y + 0.35 * fs:.1f}" text-anchor="end">{v:.0f}</text>')
        o.append(f'<line class="ks" x1="{X(0):.1f}" x2="{X(v):.1f}" y1="{y:.1f}" y2="{y:.1f}"/>')
        o.append(f'<circle class="kd {rol}" cx="{X(v):.1f}" cy="{y:.1f}" r="{0.42 * fs:.1f}"><title>{html.escape(ad)}: '
                 f'{v:.0f} dk</title></circle>')
        if aksam:
            en = hatalar_[i] == min(hatalar_)
            o.append(f'<text class="ke{" en" if en else ""}" x="{W}" y="{y + 0.35 * fs:.1f}" text-anchor="end">'
                     f'{v - x:+.0f}</text>')
    etiket = f"gerçek {x:.0f}" if aksam else f"şimdi {x:.0f}"
    o.append(f'<line class="kg" x1="{X(x):.1f}" x2="{X(x):.1f}" y1="{ust - 0.3 * fs:.1f}" y2="{H - alt:.1f}"/>'
             f'<text class="kgt" x="{X(x):.1f}" y="{ust - 0.6 * fs:.1f}" text-anchor="middle">{etiket}</text>')
    if aksam:
        o.append(f'<text class="axis" x="{W}" y="{ust - 0.6 * fs:.1f}" text-anchor="end">hata</text>')
    o.append("</svg>")
    return "".join(o)


def svg(T: dict, F: list[float], R: dict, past: list[dict], W: int = 1000, H: int = 400, fs: int = 13,
        cls: str = "") -> str:
    L, Rm, Tp, B = 3.2 * fs, 10, 12, 2.4 * fs
    lo, hi = T["odak"]
    olo, ohi = R["dis_bant"]
    ymax = max([ohi, hi, R["odak"]] + [p["odak"] for p in past] + [100])
    ymax = 100 * (int(ymax // 100) + 1)

    def X(h):
        return L + (h - X0) / (X1 - X0) * (W - L - Rm)

    def Y(v):
        return Tp + (1 - v / ymax) * (H - Tp - B)

    hrs = [X0 + i * 0.25 for i in range(int((X1 - X0) * 4) + 1)]

    def path(fn, hs=hrs):
        return "M" + " L".join(f"{X(h):.1f},{Y(fn(h)):.1f}" for h in hs)

    def band(a, b):
        up = " L".join(f"{X(h):.1f},{Y(b * at(F, h)):.1f}" for h in hrs)
        dn = " L".join(f"{X(h):.1f},{Y(a * at(F, h)):.1f}" for h in reversed(hrs))
        return f"M{up} L{dn}Z"

    o = [f'<svg class="{cls}" viewBox="0 0 {W} {H}" role="img" style="font-size:{fs}px" '
         f'aria-label="Birikimli odak dakikası: model aralığı ve gerçek">']
    for v in range(0, ymax + 1, 100 if ymax <= 600 else 200):
        o.append(f'<line class="grid" x1="{L}" x2="{W - Rm}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="axis" x="{L - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{v}</text>')
    for h in range(X0, X1 + 1, 3):
        o.append(f'<text class="axis" x="{X(h):.1f}" y="{H - 0.6 * fs:.1f}" text-anchor="middle">{h:02d}</text>')
    if T["misafir"]:
        a, b = T["misafir"]
        o.append(f'<rect class="misafir" x="{X(a):.1f}" y="{Tp}" width="{X(b) - X(a):.1f}" height="{H - Tp - B}"/>')
    for p in past:
        o.append(f'<path class="past" d="{path(lambda h, e=p["egri"]: at(e, h))}"/>')
    if R["en_iyi"]:
        e = next(p["egri"] for p in past if p["gun"] == R["en_iyi"]["gun"])
        o.append(f'<path class="best" d="{path(lambda h: at(e, h))}"/>')
    o.append(f'<path class="band-out" d="{band(olo, ohi)}"/>')
    o.append(f'<path class="band" d="{band(lo, hi)}"/>')
    o.append(f'<path class="mid" d="{path(lambda h: (lo + hi) / 2 * at(F, h))}"/>')
    t = R["t"]
    c = R["egriler"]["odak"]
    real = [h for h in hrs if h <= t] + ([t] if t not in hrs else [])
    if t > X0 and real:
        o.append(f'<path class="real" d="{path(lambda h: at(c, h), real)}"/>')
        o.append(f'<circle class="now" cx="{X(t):.1f}" cy="{Y(at(c, t)):.1f}" r="{fs * 0.38:.1f}"/>')
        if t < 24:
            o.append(f'<line class="nowline" x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{Tp}" y2="{H - B}"/>')
    o.append("</svg>")
    return "".join(o)


EK_CSS = """
.chart .past{fill:none;stroke:var(--border-strong);stroke-width:1;opacity:.45}
.chart .best{fill:none;stroke:var(--muted);stroke-width:1.5;stroke-dasharray:5 4}
.chart .band{fill:var(--accent);opacity:.16}.chart .band-out{fill:var(--accent);opacity:.06}
.chart .mid{fill:none;stroke:var(--accent);stroke-width:1.5;stroke-dasharray:3 4}
.chart .real{fill:none;stroke:var(--text);stroke-width:2.6}.chart .now{fill:var(--text)}
.chart .nowline{stroke:var(--border-strong);stroke-dasharray:2 3}.chart .misafir{fill:var(--surface-2)}
.chart .axis{font-size:inherit}.chart svg.dar{display:none}
@media (max-width:640px){.chart svg.genis{display:none}.chart svg.dar{display:block}.kpi:last-child{grid-column:1/-1}}
.nw{white-space:nowrap}
.chart .kl{fill:var(--text)}.chart .kv{fill:var(--text);font-weight:600;font-variant-numeric:tabular-nums}
.chart .ks{stroke:var(--border);stroke-width:2}
.chart .kd{stroke-width:2;stroke:var(--accent);fill:var(--bg)}.chart .kd.birincil{fill:var(--accent)}
.chart .kd.gunici{fill:var(--text);stroke:var(--text)}
.chart .kg{stroke:var(--text);stroke-width:2}.chart .kgt{fill:var(--text);font-weight:600}
.chart .ke{fill:var(--muted);font-variant-numeric:tabular-nums}.chart .ke.en{fill:var(--text);font-weight:600}
.legend i.d{width:10px;height:10px;border:2px solid var(--accent);border-radius:50%;background:var(--bg)}
.legend i.d.f{background:var(--accent)}.legend i.d.k{background:var(--text);border-color:var(--text)}
.legend{display:flex;flex-wrap:wrap;gap:6px 20px;font-size:13.5px;color:var(--muted);margin:0;padding:0;list-style:none}
.legend li{display:flex;align-items:center;gap:8px}.legend i{display:inline-block;width:18px;height:0;border-top:2.6px solid var(--text)}
.legend i.b{border:0;height:10px;background:var(--accent);opacity:.3}.legend i.p{border-top:1.5px dashed var(--muted)}
.legend i.g{border-top:1px solid var(--border-strong)}.legend i.m{border:0;height:10px;background:var(--surface-2);outline:1px solid var(--border)}
.kpi .v small{font-size:15px;color:var(--muted);font-weight:400;margin-left:4px}
.nasil .body h3{font-size:14px;font-weight:600;color:var(--text);margin:18px 0 6px}.nasil .body h3:first-child{margin-top:0}
.nasil .body h3 .meta{font-weight:400;color:var(--muted);margin-left:8px}
.nasil .body p{margin:0 0 8px}.nasil .chart{margin:6px 0 10px}
.nasil .satir{list-style:none;margin:0 0 8px;padding:0}.nasil .satir li{padding:3px 0}
@media (max-width:600px){.head h1{font-size:25px}:root{--gutter:16px}}
"""


FONT_YEDEK = (("hanken-grotesk-latin.woff2", "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,"
                 "U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD"),
              ("hanken-grotesk-latin-ext.woff2", "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,"
                 "U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C4,U+2113,U+2C60-2C7F,U+A720-A7FF"))


def font_parcalari() -> list[tuple[str, str]]:
    """[(dosya adı, unicode-range)] — tokens.css'teki @font-face'lerden (tek kaynak); okunamazsa aynı değerlerin yedeği."""
    import re
    try:
        css = TOKENS.read_text()
    except OSError:
        return list(FONT_YEDEK)
    out = []
    for blok in re.findall(r"@font-face\s*\{([^}]*)\}", css):
        ad = re.search(r"/static/font/([\w.-]+\.woff2)", blok)
        ur = re.search(r"unicode-range\s*:\s*([^;}]+)", blok)
        if ad and ur and (FONT / ad.group(1)).is_file():
            out.append((ad.group(1), ur.group(1).strip()))
    return out or list(FONT_YEDEK)


def font_css() -> str:
    """Hanken Grotesk latin + latin-ext, ikisi de data: URI olarak gömülü (CSP_PANEL font-src data:; gizli statik link
    tek dosya). Tarayıcı unicode-range'e göre yalnız gereken parçayı kullanır; ğ Ğ ş Ş İ latin-ext'te."""
    o = []
    for ad, ur in font_parcalari():
        b64 = base64.b64encode((FONT / ad).read_bytes()).decode()
        o.append('@font-face{font-family:"Hanken Grotesk";font-style:normal;font-weight:100 900;font-display:swap;'
                 f'src:url(data:font/woff2;base64,{b64}) format("woff2");unicode-range:{ur}}}')
    return "\n".join(o) + "\n"


def sayfa_css() -> str:
    """site-yap şablon stili, font gömülü (tek dosya)."""
    return font_css() + (STIL / "stil.css").read_text()


def _satirlar(f: str, e) -> str:
    return "<br>".join(f'<span class="nw">{e(x_)}</span>' for x_ in f.split("\n"))


def sayfa(T: dict, F: list[float], R: dict, past: list[dict], gun: dt.date, simdi: dt.datetime, aksam: bool) -> str:
    """Ana akış yalnız kullanıcı cümleleri: başlık, son veri, Odak / Net aktif / Geçmişe göre, birikimli odak grafiği.
    Model adları, ham tahminler, Dağılma/Şaşkınlık, karşılaştırma grafiği ve yöntem en alttaki kapalı
    "Nasıl hesaplandı?" bölümünde."""
    css = sayfa_css()
    lo, hi = T["odak"]
    alo, ahi = T["aktif"]
    dlo, dhi = T["dag"]
    a, b = R["beklenen"]
    x = R["odak"]
    dot = "accent" if x > b else ("bos" if x < a else "")      # üstü vurgu, altı boş halka; yeşil/kırmızı yok
    if R["f"] < 0.05 and not aksam:
        dot = ""
    e = html.escape
    guncel = f"{simdi:%H:%M}" if simdi.date() == gun else f"{simdi.day} {AYLAR[simdi.month - 1][:3]} {simdi:%H:%M}"
    my = R["model_yuzdelik"]
    gy = R["gecmis_yuzdelik_simdi"] if (R["f"] >= 0.05 or aksam) else None
    best = R["en_iyi"]
    best_now = R["en_iyi_simdi"]
    veri = "bugün için veri yok" if R["son"] is None else f"son veri {_hm(R['son'])}"
    misafir = (f'<li><i class="m"></i>PC başında değil varsayımı {_hm(T["misafir"][0])}–{_hm(T["misafir"][1])}</li>'
               if T["misafir"] else "")
    aralik_not = ("Tahmin: son 7 geçerli günün ortalaması (gece deneyi: hiçbir sabah modeli bunu anlamlı geçmedi). İç bant "
                  "geçmiş hatalarının %25–75'i, dış bant %10–90. LightGBM gölgede tutuluyor"
                  if T.get("yeni") else "Model aralığı: son 7 günün temposu ile LightGBM noktası arasında")
    blok_not = ("; PC başında olunmayan blok için ikisinden de o saatlerin geçmiş payı düşüldü" if T["misafir"] else "")
    ad = T.get("ad", "Model").lower()
    ham = T.get("ham") or {}
    gi = R.get("gun_ici") or []
    gs = f"{gi[-1]['saat']:02d}:00 güncel" if gi else ""
    # --- ana akış: kullanıcı dili
    odak_alt = f"{ad} {lo:.0f}–{hi:.0f}"
    if gi and not aksam:
        odak_alt += f"\n{gs} {gi[-1]['tahmin']:.0f}"
    elif R["f"] >= 0.05 and not aksam:
        odak_alt += f"\nbu saatte {a:.0f}–{b:.0f}"
    aktif_alt = f"{ad} {alo:.0f}–{ahi:.0f}"
    if gi and not aksam and gi[-1].get("aktif") is not None:
        aktif_alt += f"\n{gs} {gi[-1]['aktif']:.0f}"
    kpis = [
        ("Odak", f"{x:.0f}<small>dk</small>", odak_alt),
        ("Net aktif", f"{R['aktif']:.0f}<small>dk</small>", aktif_alt),
        ("Geçmişe göre", _pct(gy) if gy is not None else "–",
         (f"geçmiş günlerin bu saatinden iyi\n{len(past)} günün en iyisi bu saatte {best_now['odak']:.0f} dk"
          if best_now and gy is not None else "gün başlayınca")),
    ]
    k_html = "".join(f'<div class="kpi"><h3>{e(h)}</h3><div class="v">{v}</div><div class="f">{_satirlar(f, e)}</div></div>'
                     for h, v, f in kpis)
    uyari = ('<p class="lede">Bugünün tahmini eksik girdiyle yapıldı; ayrıntısı en altta.</p>' if T["uyarilar"] else "")
    # --- "Nasıl hesaplandı?": geliştirici ayrıntısı
    if not T.get("yeni") and ham.get("son7") is not None:     # eski biçim: "model 328 · son7 228" (ham, blok düşülmeden)
        ham_odak = f"model {ham['birincil']:.0f} · son7 {ham['son7']:.0f}"
        if T["misafir"]:
            ham_odak += f" · blok düşülünce {lo:.0f}–{hi:.0f}"
    else:
        ham_odak = f"{ad} {lo:.0f}–{hi:.0f}"
        if ham.get("lightgbm") is not None and T.get("yeni"):
            ham_odak += f" · LightGBM {ham['lightgbm'] * ham.get('ko', 1):.0f}"
    dag_alt = f"{ad} %{dlo * 100:.0f}–{dhi * 100:.0f}"
    if gi and not aksam and gi[-1].get("dagilma") is not None:
        dag_alt += f" · {gs} %{gi[-1]['dagilma'] * 100:.0f}"
    ham_satir = [f"Odak tahmini: {ham_odak}" + (f" · {gs} {gi[-1]['tahmin']:.0f}" if gi and not aksam else ""),
                 f"Dağılma (net aktif sürenin dağıtıcı uygulamalardaki payı): %{R['dag_pay'] * 100:.0f} · {dag_alt}",
                 ("Şaşkınlık (gerçek değer, tahminin geçmiş hatalarıyla kurulan dağılımın hangi yüzdeliğinde): "
                  + (_pct(my) if my is not None else "gün başlayınca"))]
    if best:
        ham_satir.append(f"Geçmiş {len(past)} günün en iyisi {best['odak']:.0f} dk ({_gun_ad(best['gun'])})"
                         + ("; bugün onu geçtin." if x > best["odak"] else "."))
    k_w, k_d = svg_kiyas(T, R, aksam, 1000, 13, "genis"), svg_kiyas(T, R, aksam, 400, 12, "dar", kisa=True)
    ham_not = ""
    if T["misafir"] and ham.get("son7") is not None:
        hk = [f"model {ham['birincil']:.0f}" if not T.get("yeni") else f"{ad} {ham['birincil']:.0f}", f"son 7 gün {ham['son7']:.0f}"]
        ham_not = (f" Ham tahminler {', '.join(hk)} dk; PC başında olunmayan {_hm(T['misafir'][0])}–{_hm(T['misafir'][1])} "
                   f"bloğunun geçmiş payı (%{(1 - ham.get('ko', 1)) * 100:.0f}) düşüldü.")
    gi_not = ""
    if gi:
        g = gi[-1]
        gi_not = (f" {g['saat']:02d}:00 güncel: o saate kadar bilinen {g['bilinen']:.0f} dk + son 7 günün kalan saatleri "
                  f"{g['kalan']:.0f} dk.")
    elif not aksam:
        gi_not = " 12:00 ve 16:00'da güncellenmiş tahmin eklenir."
    leg = ('<li><i class="d f"></i>birincil</li><li><i class="d"></i>'
           + ("gölge" if T.get("yeni") else "son 7 gün") + '</li>'
           + ('<li><i class="d k"></i>gün içi güncel</li>' if gi else ""))
    km = _kiyas_metni(T)
    kiyas_html = (f'''<h3>Tahminler <span class="meta">günlük odak, dk{" · sağda hata" if aksam else ""}</span></h3>
{f"<p>{e(km[0].upper() + km[1:])} dedi.</p>" if km else ""}
<div class="chart">{k_w}{k_d}</div>
<ul class="legend">{leg}<li><i></i>{"gerçek" if aksam else "şimdiye kadar"}</li></ul>
<p>{e((gi_not + ham_not).strip())}</p>''' if k_w else "")
    uyari_ay = "".join(f"<li>Tahmin eksik girdiyle: {e(u)}</li>" for u in T["uyarilar"])
    nasil = f'''<section class="panel nasil"><details><summary>Nasıl hesaplandı?</summary><div class="body">
<h3>Bu sayfa</h3>
<p>Tahmin donduruldu: {e(T['uretim'][:16].replace('T', ' '))} · {e(veri)} · sayfa 5 dakikada bir yenilenir.</p>
{f'<ul class="satir">{uyari_ay}</ul>' if uyari_ay else ""}
{f'<p>{e(T["dogruluk"])}</p>' if T.get("dogruluk") else ""}
<h3>Ham sayılar</h3>
<ul class="satir">{"".join(f"<li>{e(s_)}</li>" for s_ in ham_satir)}</ul>
{kiyas_html}
<h3>Yöntem</h3>
<p>{e(aralik_not)}{blok_not}. Saatlere dağılım geçmiş {e(T['yer'])} günlerinin saat profilinden.</p>
<p>12:00 / 16:00 güncel tahmin: o saate kadar bilinen odak (25 dk'yı doldurmuş blokların o ana kadarki kısmı) + son 7 geçerli
günün kalan saatlerindeki ortalama odak. Gece deneyinde (38 gün) günlük hatayı 12:00'de 23, 16:00'da 29 dk azalttı.
Net aktif ve dağılma için de aynısı: o saate kadarki gerçek + son 7 günün kalan saatleri (dağılmada 12:00 ve 16:00'da
son 7 günü anlamlı geçti; öğrenilmiş düzeltme eklenmedi).</p>
<p>Şaşkınlık: model aralığının ortasına modelin geçmiş hatalarını ({e(str(T.get('egitim_gun') or ''))} günlük eğitim, zaman sıralı CV)
ekleyip bu saate ölçekledim; gerçek değer o dağılımın hangi yüzdeliğinde. Açık bant %10–90.</p>
<p>Odak: en az 25 dk süren, dağıtıcı payı %10'un altındaki blok (cfv.worktrack_analiz). Net aktif: 1 saatten uzun tek pencere hariç.</p>
</div></details></section>'''
    return f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light"><meta name="robots" content="noindex">
<meta http-equiv="refresh" content="300">
<title>Bugün: tahmin ve gerçek</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='6' fill='%232a6fdb'/%3E%3C/svg%3E">
<style>{css}{EK_CSS}</style></head><body>
<header class="top"><span class="brand">CFV · Bugün</span><span class="meta">{e(_tarih(gun))} · güncellendi {e(guncel)} ·
<a href="boyle-devam-edersen.html">Böyle devam edersen →</a></span></header>
<main><div class="page">
<section class="head">
<h1><span class="dot {dot}"></span>{e(cumle(T, R, aksam))}</h1>
<p class="lede">{e(veri[0].upper() + veri[1:])}</p>
{uyari}
</section>
<section class="kpis">{k_html}</section>
<section class="panel"><h2>Birikimli odak <span class="meta">dakika, saat saat</span></h2>
<div class="chart">{svg(T, F, R, past, 1000, 420, 13, "genis")}{svg(T, F, R, past, 400, 300, 12, "dar")}</div>
<ul class="legend"><li><i></i>bugün</li><li><i class="b"></i>{e(ad)} aralığı{" (%50 / %80)" if T.get("yeni") else ""}</li><li><i class="p"></i>en iyi gün</li>
<li><i class="g"></i>geçmiş günler</li>{misafir}</ul>
</section>
{nasil}
</div></main>
<footer>cfv-site · gelecek paneli · yalnız sayılar</footer>
</body></html>
"""


# ------------------------------------------------------------------------------------------- ana
def uret(gun: dt.date, simdi: dt.datetime) -> str:
    T = tahmin_oku(tahmin_dir() / "donmus" / f"{gun.isoformat()}.json")
    P = T["panel"]                    # gece dondurması: dondurma anının profili/geçmişi/CV hatası (yoksa güncel dosyalar)
    F = profil(P.get("saat_profili") or verim_dir() / "saat-profili.tsv", T["yer"], T["misafir"])
    cat = wa.Kategorici(wa.load_extra())
    tum = bugun_satirlari(aktivite_path(), gun, onceki=8)          # son 7 günün saat profili için 8 gün geriden
    d0 = _gun0(gun)
    rows = [r for r in tum if float(r["start"]) >= d0 - 6 * 3600]
    G = gerceklesen(rows, gun, cat)
    bl = odak_bloklari(tum, cat)
    gecmis7 = [gun - dt.timedelta(days=k) for k in range(1, 8)]
    gec = gecerli_gunler(tum, gecmis7, verim_dir() / "gunluk-verim.tsv")
    s7 = son7_saat(bl, gun, gec)
    sad = saat_aktif_dag(tum, sorted(gec) + [gun], cat)
    s7_ad = son7_aktif_dag(sad, gun, gec)
    past = gecmis(P.get("gecmis_odak") or tahmin_dir() / "ozellikler.tsv", wa.out_dir() / "odak_bloklari.tsv", gun)
    err = ([g - m for _, g, m in P["cv_odak"]] if P.get("cv_odak") else hatalar(tahmin_dir() / "cv-odak_dk.tsv"))
    if simdi.date() > gun:
        t, aksam = 24.0, True
    elif simdi.date() < gun:
        t, aksam = 0.0, False
    else:
        t = simdi.hour + simdi.minute / 60
        aksam = simdi.hour >= AKSAM_SAAT
    R = hesapla(T, F, G, past, err, t, aksam)
    R["gun_ici"] = gun_ici(bl, s7, gun, t, G["son"], T["misafir"], s7_ad, sad.get(gun))
    return sayfa(T, F, R, past, gun, simdi, aksam)


def son_tahmin_gunu(bugun: dt.date) -> dt.date | None:
    """Bugünün tahmini varsa bugün; yoksa en son geçmiş gün (gece yarısı sonrası, yeni tahmin donmadan: dünün sonucu);
    hiç geçmiş yoksa en yakın gelecek gün (akşam donan yarın tahmini: "gün henüz başlamadı")."""
    gunler = []
    for f in (tahmin_dir() / "donmus").glob("*.json"):
        try:
            gunler.append(dt.date.fromisoformat(f.stem))
        except ValueError:
            continue
    gecmis_ = [g for g in gunler if g <= bugun]
    return max(gecmis_) if gecmis_ else min(gunler, default=None)


def yaz(p: Path, text: str):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cfv_site.gelecek")
    ap.add_argument("--gun", help="YYYY-AA-GG (varsayılan bugün)")
    ap.add_argument("--simdi", help="HH:MM (test için)")
    ap.add_argument("--cikti", default=os.environ.get("CFV_GELECEK_CIKTI"))
    a = ap.parse_args(argv)
    now = dt.datetime.now(DEFAULT_TZ)
    gun = dt.date.fromisoformat(a.gun) if a.gun else son_tahmin_gunu(now.date())
    if gun is None:
        print("dondurulmuş tahmin yok", file=sys.stderr)
        return 3
    if a.simdi:
        hh, mm = map(int, a.simdi.split(":"))
        now = dt.datetime.combine(gun, dt.time(hh, mm), DEFAULT_TZ)
    if not (tahmin_dir() / "donmus" / f"{gun.isoformat()}.json").is_file():
        print(f"dondurulmuş tahmin yok: {gun}", file=sys.stderr)
        return 3
    text = uret(gun, now)
    if a.cikti:
        yaz(Path(a.cikti), text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
