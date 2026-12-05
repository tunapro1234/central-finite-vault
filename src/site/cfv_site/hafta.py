"""Hafta (/hafta, /hafta/2026-W49) — PLAN §4.6, Faz 3. "Bu hafta neye yetti, deneyler tutuyor mu?"

Bölümler: hakem kartı + "böyle giderse" · zaman bütçesi (≤ 5 bullet, sa/hafta tek ölçek; darboğaz payı ayrı) ·
7 mini şerit · uzun vade + "iyi dönem" çizgisi · deney kartları (4–17 Ara).

Veri (gerçek kip, salt okunur):
- zihin/gunluk.tsv: YALNIZ tarih + *_dk sayı sütunları (BUTCE_SUTUN). Metin/tema/agent/duygu sütunlarına bakılmaz.
- verim/mola.tsv: YALNIZ tarih, dilim, dk.
- tahmin/ozellikler.tsv: YALNIZ tarih, odak_dk (uzun vade; Bugün'ün geçmişiyle aynı kaynak).
- hakem/<yıl>-W<hafta>.md: ilk 3 dolu satır.
Sağlık verisi yok. Yarım haftada sayı haftalık eşdeğere büyütülmez (ham toplam + "5/7 gün").
Başlık = grafik: her başlık sayısı grafikle aynı alandan gelir; rapor.denetle() bunu sınar.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import math
import os
import random
import re
import statistics
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site import bicim, kabuk

NB = bicim.NB
CFV = Path(os.environ.get("CFV_KOK", "/srv/cfv"))
HAFTA_ILK = dt.date(2026, 8, 3)               # veri başlangıcının haftası (Pzt)

# (kod, ad, kaynak, hedef, tür, birim) — yon/hedefler-v2-oneri.md §1–2 (4 hafta hedefi)
BUTCE = (
    ("ders", "Ders", "ders_dk", 5.0, "hedef", "sa"),
    ("ogrenme", "Öğrenme", "ogrenme_dk", 2.5, "hedef", "sa"),
    ("operasyon", "Operasyon", "operasyon_dk", 4.0, "tavan", "sa"),
    ("burokrasi", "Bürokrasi", "burokrasi_dk", 1.0, "tavan", "sa"),
    ("darbogaz", "Darboğaz", "review_pay", 18.0, "tavan", "%"),
)
BUTCE_SUTUN = ("toplam_dk", "ders_dk", "ogrenme_dk", "operasyon_dk", "review_dk", "burokrasi_dk")

DENEY_BAS, DENEY_BIT = dt.date(2026, 12, 4), dt.date(2026, 12, 17)
DENEYLER = (
    {"kod": "yol", "ad": "Gidiş yolu = ders bloğu", "kim": "okul günleri",
     "olcu": "gidişte ≥ 20 dk ders içeriği", "hedef_metin": "okul günlerinin %60'ı"},
    {"kod": "ogle", "ad": "Öğle molası 40 dk", "kim": "ev günleri",
     "olcu": "12–15 arası en uzun mola ≤ 40 dk", "hedef_metin": "önce medyan 54 dk"},
    {"kod": "ders", "ad": "Ders saati sabit", "kim": "her gün",
     "olcu": "ders + öğrenme ≥ 45 dk", "hedef_metin": "haftada 4 gün"},
)
OGLE_ESIK, OGLE_DILIM, MOLA_EN_KISA = 40, "12-15", 10
DERS_ESIK = 45
IYI_DONEM = ("Ekim", dt.date(2026, 10, 1), dt.date(2026, 10, 31))
UZUN_HAFTA = 18


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def sa(x: float | None, ondalik: int = 1) -> str:
    """2.5 → '2,5 sa' · 6.0 → '6 sa'"""
    if x is None:
        return "—"
    v = round(x, ondalik)
    s = (f"{v:.{ondalik}f}".rstrip("0").rstrip(".") if ondalik else f"{v:.0f}").replace(".", ",")
    return f"{s}{NB}sa"


def kisa_tarih(g: dt.date) -> str:
    return f"{g.day} {bicim.AY[g.month - 1]}"


def aralik_metin(a: dt.date, b: dt.date) -> str:
    return f"{a.day}–{b.day} {bicim.AY[b.month - 1]}" if a.month == b.month else f"{kisa_tarih(a)} – {kisa_tarih(b)}"


# ------------------------------------------------------------------------------------------- hafta
HAFTA_RE = re.compile(r"^(\d{4})-W(\d{2})$")


def hafta_pzt(etiket: str | None, bugun: dt.date) -> dt.date:
    """'2026-W49' → o haftanın Pazartesi'si; None → bu hafta. Gelecek / veri öncesi hafta ValueError."""
    if not etiket:
        return bugun - dt.timedelta(days=bugun.weekday())
    m = HAFTA_RE.match(etiket)
    if not m:
        raise ValueError("hafta")
    pzt = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    if pzt > bugun or pzt < HAFTA_ILK:
        raise ValueError("hafta aralık dışı")
    return pzt


def etiket(pzt: dt.date) -> str:
    y, w, _ = pzt.isocalendar()
    return f"{y}-W{w:02d}"


# ------------------------------------------------------------------------------------------- kaynaklar
def _tsv(p: Path, sutunlar: tuple[str, ...]) -> list[dict]:
    """Yalnız istenen sütunlar okunur (diğerleri bellekte bile tutulmaz)."""
    if not p.is_file():
        return []
    out = []
    with p.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            out.append({k: r.get(k) for k in sutunlar})
    return out


def _f(v) -> float:
    try:
        x = float(v)
        return 0.0 if math.isnan(x) else x
    except (TypeError, ValueError):
        return 0.0


class Kaynak:
    """Gerçek veri. Her metod {gün iso: ...} döner."""

    def zihin(self, bugun: dt.date | None = None) -> dict[str, dict]:
        rows = _tsv(CFV / "zihin" / "gunluk.tsv", ("tarih",) + BUTCE_SUTUN)
        return {r["tarih"]: {k: _f(r[k]) for k in BUTCE_SUTUN} for r in rows if r.get("tarih")}

    def ogle(self, bugun: dt.date | None = None) -> dict[str, float]:
        """Gün → 12–15 arası 10 dk'yı aşan en uzun PC molası (dk). Mola kaydı olan (PC açık) ama öğle molası
        olmayan gün 0 dk sayılır."""
        out: dict[str, float] = {}
        for r in _tsv(CFV / "verim" / "mola.tsv", ("tarih", "dilim", "dk")):
            if not r.get("tarih"):
                continue
            v = _f(r["dk"]) if r["dilim"] == OGLE_DILIM and _f(r["dk"]) > MOLA_EN_KISA else 0.0
            out[r["tarih"]] = max(out.get(r["tarih"], 0.0), v)
        return out

    def odak(self, bugun: dt.date) -> dict[str, float]:
        """Günlük odak (Bugün'ün geçmişiyle aynı alan: ozellikler.tsv odak_dk + eksik son günler odak bloklarından)."""
        from cfv_site import gelecek as gl, kokpit
        out = {r["tarih"]: _f(r["odak_dk"]) for r in _tsv(gl.tahmin_dir() / "ozellikler.tsv", ("tarih", "odak_dk"))
               if r.get("tarih") and r.get("odak_dk") not in (None, "", "nan")}
        for p in kokpit.gecmis_gunler(bugun):
            out.setdefault(p["gun"], p["odak"])
        return out

    def tipler(self, bugun: dt.date) -> dict[str, str]:
        from cfv_site import kokpit
        return {p["gun"]: p["tip"] for p in kokpit.gecmis_gunler(bugun)}

    def hakem(self, et: str) -> list[str] | None:
        p = Path(os.environ.get("CFV_HAKEM", str(CFV / "hakem"))) / f"{et}.md"
        if not p.is_file():
            return None
        sat = [re.sub(r"^[#>*\-\s]+", "", s).strip() for s in p.read_text(encoding="utf-8").splitlines()]
        return [s for s in sat if s][:3]


class Sentetik(Kaynak):
    """Örnek veri: tarihten tohumlanmış, kararlı. Gerçek veriyle hiçbir bağı yok."""

    @staticmethod
    def _r(g: dt.date, tuz: str) -> random.Random:
        return random.Random(f"{g.isoformat()}-{tuz}")

    def _gunler(self, bugun: dt.date):
        g = HAFTA_ILK
        while g <= bugun:
            yield g
            g += dt.timedelta(days=1)

    def zihin(self, bugun: dt.date | None = None) -> dict[str, dict]:
        bugun = bugun or dt.date.today()
        out = {}
        for g in self._gunler(bugun - dt.timedelta(days=2)):        # gerçek gibi 2 gün geriden gelir
            r = self._r(g, "z")
            hs = g.weekday() >= 5
            deney = g >= DENEY_BAS
            d = {"ders_dk": max(0.0, r.gauss(40 if deney else 12, 18)) if not hs or r.random() < .5 else 0.0,
                 "ogrenme_dk": max(0.0, r.gauss(22 if deney else 8, 10)),
                 "operasyon_dk": max(0.0, r.gauss(30 if not hs else 10, 15)),
                 "review_dk": max(0.0, r.gauss(28, 10)),
                 "burokrasi_dk": max(0.0, r.gauss(6, 6))}
            d["toplam_dk"] = sum(d.values()) + max(0.0, r.gauss(70, 25))
            out[g.isoformat()] = {k: round(v, 1) for k, v in d.items()}
        return out

    def ogle(self, bugun: dt.date | None = None) -> dict[str, float]:
        bugun = bugun or dt.date.today()
        out = {}
        for g in self._gunler(bugun - dt.timedelta(days=1)):
            if g.weekday() >= 5:
                continue
            r = self._r(g, "o")
            out[g.isoformat()] = round(max(12.0, r.gauss(36 if g >= DENEY_BAS else 54, 9)))
        return out

    def odak(self, bugun: dt.date) -> dict[str, float]:
        out = {}
        for g in self._gunler(bugun - dt.timedelta(days=1)):
            r = self._r(g, "d")
            ekim = 1.25 if g.month == 10 else 1.0
            out[g.isoformat()] = round(max(0.0, r.gauss((150 if g.weekday() < 5 else 110) * ekim, 45)))
        return out

    def tipler(self, bugun: dt.date) -> dict[str, str]:
        return {g.isoformat(): ("okul günü" if g.weekday() in (1, 3) else "hafta sonu" if g.weekday() >= 5
                                else "ev hafta içi") for g in self._gunler(bugun)}

    def hakem(self, et: str) -> list[str] | None:
        return None


# ------------------------------------------------------------------------------------------- hesap
def _butce_degerleri(zihin: dict[str, dict], gunler: list[dt.date]) -> dict[str, float | None]:
    sat = [zihin[g.isoformat()] for g in gunler if g.isoformat() in zihin]
    if not sat:
        return {k: None for k, *_ in BUTCE}
    top = {c: sum(s[c] for s in sat) for c in BUTCE_SUTUN}
    out: dict[str, float | None] = {}
    for kod, _, kay, *_ in BUTCE:
        if kay == "review_pay":
            out[kod] = 100 * top["review_dk"] / top["toplam_dk"] if top["toplam_dk"] else None
        else:
            out[kod] = top[kay] / 60
    return out


def butce(zihin: dict[str, dict], pzt: dt.date, son: dt.date) -> dict:
    """Bu hafta (Pzt..son) ham toplamlar + geçen haftanın tam değerleri (bullet bu değerden kayar)."""
    bu = [pzt + dt.timedelta(days=i) for i in range((son - pzt).days + 1)]
    veri_g = [g for g in bu if g.isoformat() in zihin]
    gecen = [pzt - dt.timedelta(days=7 - i) for i in range(7)]
    V, G = _butce_degerleri(zihin, bu), _butce_degerleri(zihin, gecen)
    pay = len(veri_g) / 7                     # yolunda mı: hedefe/tavana haftanın geçen payı kadar yaklaşıldı mı
    sa_olcek = max([h for _, _, _, h, _, b in BUTCE if b == "sa"]
                   + [v for k, v in list(V.items()) + list(G.items()) if v is not None and k != "darbogaz"])
    sa_olcek = max(2.0, math.ceil(sa_olcek * 1.15))
    satir = []
    for kod, ad, _, hedef, tur, birim in BUTCE:
        v, gv = V[kod], G[kod]
        olcek = sa_olcek if birim == "sa" else 50.0
        if v is None:
            yolunda = None
        elif birim == "%":
            yolunda = v <= hedef
        elif tur == "hedef":
            yolunda = v >= hedef * pay - 1e-9
        else:
            yolunda = v <= hedef * max(pay, 1e-9) + 1e-9
        if birim == "sa":
            deger_m = sa(v)
            hedef_m = (f"{sa(v)} / {sa(hedef)}" if tur == "hedef" else f"{sa(v)} · tavan {sa(hedef)}")
        else:
            deger_m = "—" if v is None else f"%{v:.0f}"
            hedef_m = f"{deger_m} · tavan %{hedef:.0f}"
        satir.append({"kod": kod, "ad": ad, "deger": None if v is None else round(v, 2),
                      "gecen": None if gv is None else round(gv, 2), "hedef": hedef, "tur": tur, "birim": birim,
                      "olcek": olcek, "metin": hedef_m if v is not None else "veri yok", "yolunda": yolunda})
    n = len(satir)
    iyi = sum(1 for s in satir if s["yolunda"])
    son_veri = max(veri_g) if veri_g else None
    if not veri_g:
        baslik = f"{n} kalem · bu hafta henüz veri yok"
    elif not iyi:
        baslik = f"{n} kalem · hiçbiri yolunda değil"
    else:
        baslik = f"{n} kalem · {iyi}{_iyelik_si(iyi)} yolunda"
    return {"satirlar": satir, "baslik": baslik, "iyi": iyi,
            "veri_gun": len(veri_g), "son_veri": son_veri, "pay": pay}


def _iyelik_si(n: int) -> str:
    from cfv_site import oneri
    return "'" + oneri._iyelik(n)


def boyle_giderse(B: dict, gecen_gun: int) -> str | None:
    """Bu hafta, haftanın geçen kısmındaki hızla giderse en çok sapan kalem nereye varır (yalnız açık hafta)."""
    if not B["veri_gun"] or B["veri_gun"] >= 7:
        return None
    en, en_sapma = None, 0.0
    for s in B["satirlar"]:
        if s["deger"] is None or s["birim"] != "sa":
            continue
        varis = s["deger"] * 7 / B["veri_gun"]
        sapma = (s["hedef"] - varis) / s["hedef"] if s["tur"] == "hedef" else (varis - s["hedef"]) / s["hedef"]
        if sapma > en_sapma:
            en, en_sapma = (s, varis), sapma
    if not en:
        return "Böyle giderse bütçenin hepsi hafta sonunda yerinde."
    s, varis = en
    ad = s["ad"].lower() if s["kod"] != "burokrasi" else "bürokrasi"
    return (f"Böyle giderse hafta sonu {ad} ~{sa(varis)} "
            f"({'hedef' if s['tur'] == 'hedef' else 'tavan'} {sa(s['hedef'])}).")


def uzun_vade(odak: dict[str, float], bugun: dt.date) -> dict | None:
    """Haftalık ortalama günlük odak (PC günleri, tamamlanmış haftalar) + 'iyi dönem' sabit çizgisi."""
    pzt0 = bugun - dt.timedelta(days=bugun.weekday())
    haftalar = []
    for k in range(UZUN_HAFTA, 0, -1):
        a = pzt0 - dt.timedelta(weeks=k)
        if a < HAFTA_ILK:
            continue
        v = [odak.get((a + dt.timedelta(days=i)).isoformat(), 0) for i in range(7)]
        v = [x for x in v if x > 0]                          # PC günü: odak > 0
        haftalar.append({"pzt": a.isoformat(), "ort": round(statistics.fmean(v), 1) if len(v) >= 3 else None,
                         "n": len(v)})
    ad, a, b = IYI_DONEM
    iyi_v = [v for g, v in odak.items() if a.isoformat() <= g <= b.isoformat() and v > 0]
    dolu = [h for h in haftalar if h["ort"] is not None]
    if len(dolu) < 4:
        return None
    son4 = dolu[-4:]
    son4_ort = statistics.fmean(h["ort"] for h in son4)
    iyi = statistics.fmean(iyi_v) if iyi_v else None
    cumle = f"Son 4 hafta günde {bicim.sure(son4_ort)}"
    fark = None
    if iyi:
        fark = round(100 * (son4_ort - iyi) / iyi)
        cumle += f" · {ad}'e göre {'+' if fark > 0 else bicim.EKSI if fark < 0 else '±'}%{abs(fark)}"
    return {"haftalar": haftalar, "son4": [h["pzt"] for h in son4], "son4_ort": round(son4_ort, 1),
            "iyi": None if iyi is None else round(iyi, 1), "iyi_ad": ad, "fark": fark, "cumle": cumle}


def _guc(onceki: list[float], n_deney: int) -> int | None:
    """Önce/deney karşılaştırmasında görülebilecek en küçük fark (≈ %80 güç, iki yanlı %5): 2,8·sd·√(1/n1+1/n2)."""
    if len(onceki) < 4 or n_deney < 2:
        return None
    sd = statistics.stdev(onceki)
    return int(5 * math.ceil(2.8 * sd * math.sqrt(1 / len(onceki) + 1 / n_deney) / 5))


def deneyler(K: Kaynak, zihin: dict, ogle: dict, tip: dict, bugun: dt.date) -> list[dict]:
    bit = min(DENEY_BIT, bugun - dt.timedelta(days=1))       # bugün henüz bitmedi
    gunler = [DENEY_BAS + dt.timedelta(days=i) for i in range((bit - DENEY_BAS).days + 1)] if bit >= DENEY_BAS else []
    toplam_gun = (DENEY_BIT - DENEY_BAS).days + 1
    sonuc_g = DENEY_BIT + dt.timedelta(days=1)
    out = []
    for D in DENEYLER:
        nokta: list[str] = []           # "1" tuttu · "0" tutmadı · "-" veri yok
        guc = None
        if D["kod"] == "yol":
            uygun = [g for g in gunler if tip.get(g.isoformat()) == "okul günü"]
            nokta = ["-" for _ in uygun]
            not_ = "Ölçü henüz bağlı değil (yolda telefondan ders içeriği)."
        elif D["kod"] == "ogle":
            uygun = [g for g in gunler if tip.get(g.isoformat(), "ev hafta içi") == "ev hafta içi"]
            for g in uygun:
                v = ogle.get(g.isoformat())
                nokta.append("-" if v is None else "1" if v <= OGLE_ESIK else "0")
            onceki = [v for gs, v in ogle.items() if gs < DENEY_BAS.isoformat()
                      and gs >= (DENEY_BAS - dt.timedelta(weeks=8)).isoformat()
                      and tip.get(gs, "ev hafta içi") == "ev hafta içi"]
            guc = _guc(onceki, 8)
            not_ = f"±{guc}{NB}dk'dan küçük fark görülemez" if guc else "Önceki dönem verisi az"
        else:
            uygun = gunler
            for g in uygun:
                z = zihin.get(g.isoformat())
                nokta.append("-" if z is None else "1" if z["ders_dk"] + z["ogrenme_dk"] >= DERS_ESIK else "0")
            not_ = "Önce haftada 0,5 gün"
        tuttu = nokta.count("1")
        olculen = sum(1 for x in nokta if x != "-")
        out.append({**D, "aralik": aralik_metin(DENEY_BAS, DENEY_BIT), "nokta": nokta, "tuttu": tuttu,
                    "olculen": olculen, "gun": f"{min(len(gunler), toplam_gun)}/{toplam_gun} gün",
                    "sonuc": ("açık" if bugun > DENEY_BIT else f"Sonuç {kisa_tarih(sonuc_g)} sabahı"),
                    "guc": guc, "not": not_})
    return out


def topla(simdi: dt.datetime | None = None, sentetik: bool = True, store=None, hafta: str | None = None) -> dict:
    from cfv_site import kokpit
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    bugun = simdi.date()
    pzt = hafta_pzt(hafta, bugun)
    paz = pzt + dt.timedelta(days=6)
    acik = paz >= bugun
    son = min(paz, bugun)
    K: Kaynak = Sentetik() if sentetik else Kaynak()
    zihin, ogle = K.zihin(bugun), K.ogle(bugun)
    tip = K.tipler(bugun)
    et = etiket(pzt)
    B = butce(zihin, pzt, son)
    gecen_gun = (son - pzt).days + 1
    hk = K.hakem(et)
    if hk:
        hakem = {"satirlar": hk, "durum": "yazildi"}
    elif acik:
        hakem = {"satirlar": ["Hafta henüz kapanmadı · hakem Pazar 21:30'da yazar."], "durum": "acik"}
    else:
        hakem = {"satirlar": ["Bu hafta için hakem raporu yok."], "durum": "yok"}
    gunler = []
    for i in range(7):
        g = pzt + dt.timedelta(days=i)
        if g > bugun:
            gunler.append({"g": g.isoformat(), "ad": bicim.GUN[i], "gelecek": True, "bloklar": [], "odak": None})
            continue
        try:
            Kg = kokpit.topla(simdi, sentetik, store=store, gun=g)
            bl = [{"a": b["a"], "b": b["b"], "dk": b["dk"]} for b in Kg["serit"]["bloklar"]]
            od = Kg["odak"]
        except Exception:  # noqa: BLE001  bir günün verisi bozuksa hafta yine açılır
            bl, od = [], None
        gunler.append({"g": g.isoformat(), "ad": bicim.GUN[i], "gelecek": False, "bugun": g == bugun,
                       "bloklar": bl, "odak": od})
    odak_top = sum(x["odak"] or 0 for x in gunler)
    W = {
        "etiket": et, "no": pzt.isocalendar()[1], "pzt": pzt.isoformat(), "aralik": aralik_metin(pzt, paz),
        "acik": acik, "gecen_gun": gecen_gun, "gun_metin": f"{gecen_gun}/7 gün",
        "onceki": etiket(pzt - dt.timedelta(days=7)) if pzt - dt.timedelta(days=7) >= HAFTA_ILK else None,
        "sonraki": etiket(pzt + dt.timedelta(days=7)) if not acik else None,
        "sentetik": sentetik, "hakem": hakem, "butce": B,
        "boyle": boyle_giderse(B, gecen_gun) if acik else None,
        "gunler": gunler, "odak_top": odak_top,
        "gunler_baslik": f"7 gün · toplam {bicim.sure(odak_top)} odak",
        "uzun": uzun_vade(K.odak(bugun), bugun),
        "deneyler": deneyler(K, zihin, ogle, tip, bugun),
    }
    if B["son_veri"] and B["son_veri"] < son:
        W["veri_notu"] = f"Bütçe verisi {kisa_tarih(B['son_veri'])} dahil, {B['veri_gun']} gün."
    return W


# ------------------------------------------------------------------------------------------- HTML
def _yz(x: float, o: float) -> str:
    return f"{max(0.0, min(100.0, 100 * x / o)):.2f}%"


def bullet_html(s: dict) -> str:
    o, v = s["olcek"], s["deger"]
    asim = s["tur"] == "tavan" and s["deger"] is not None and s["deger"] > s["hedef"]   # tavan aşıldı: tek uyarı rengi
    sinif = "b-satir" + (" b-tavan" if s["tur"] == "tavan" else "") + (" b-asim" if asim else "")
    iz = [f'<div class="b-iz">']
    if s["tur"] == "tavan":
        iz.append(f'<span class="b-tavan-alan" style="--x:{_yz(s["hedef"], o)}"></span>')
    if v is not None:
        s0 = (s["gecen"] if s["gecen"] is not None else 0) / o
        iz.append(f'<span class="b-dolgu" style="--s0:{min(1.0, s0):.4f};--s:{min(1.0, v / o):.4f}" '
                  f'data-t0="{s["gecen"] if s["gecen"] is not None else 0}" data-t1="{v}"></span>')
    iz.append(f'<span class="b-centik" style="--x:{_yz(s["hedef"], o)}"></span></div>')
    durum = ("" if s["yolunda"] is None else
             '<i class="nokta n-normalde" aria-hidden="true"></i>' if s["yolunda"] else
             '<i class="nokta n-altinda" aria-hidden="true"></i>')
    return (f'<li class="{sinif}" data-kod="{s["kod"]}"><span class="b-ad">{durum}{_e(s["ad"])}</span>{"".join(iz)}'
            f'<span class="b-deger">{_e(s["metin"])}</span></li>')


def serit_mini(gun: dict, i: int) -> str:
    bl = "".join(f'<i style="left:{100 * (max(b["a"], 6) - 6) / 18:.2f}%;width:{100 * (min(b["b"], 24) - max(b["a"], 6)) / 18:.2f}%"></i>'
                 for b in gun["bloklar"] if b["b"] > 6)
    od = "" if gun["odak"] is None else bicim.sure(gun["odak"])
    sinif = "m-gun" + (" m-gelecek" if gun["gelecek"] else "") + (" m-bugun" if gun.get("bugun") else "")
    ic = (f'<span class="m-ad">{_e(gun["ad"])}</span><span class="m-serit">{bl}</span>'
          f'<span class="m-odak" data-t1="{gun["odak"] if gun["odak"] is not None else ""}">{_e(od)}</span>')
    if gun["gelecek"]:
        return f'<li class="{sinif}" style="--i:{i}">{ic}</li>'
    href = "/" if gun.get("bugun") else f"/gun/{gun['g']}"
    return f'<li class="{sinif}" style="--i:{i}"><a href="{href}">{ic}</a></li>'


def uzun_svg(U: dict, W: int = 640, H: int = 140) -> str:
    hs = U["haftalar"]
    vals = [h["ort"] for h in hs if h["ort"] is not None] + ([U["iyi"]] if U["iyi"] else [])
    ust = max(vals + [60]) * 1.12
    n = len(hs)

    def X(i):
        return 8 + i * (W - 16) / max(1, n - 1)

    def Y(v):
        return H - 4 - v / ust * (H - 12)

    yol, p = [], []
    for i, h in enumerate(hs):
        if h["ort"] is None:                 # kayıt yok: çizgi kesilir
            if p:
                yol.append(p)
            p = []
            continue
        p.append((X(i), Y(h["ort"])))
    if p:
        yol.append(p)
    parca = [f'<svg class="uzun-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="none" role="img" aria-label="{_e(U["cumle"])}">']
    adim = 60 * max(1, math.ceil(ust / 60 / 4))
    for v in range(adim, int(ust), adim):
        parca.append(f'<line class="u-izgara" x1="0" x2="{W}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>')
    parca.append(f'<line class="u-taban" x1="0" x2="{W}" y1="{Y(0):.1f}" y2="{Y(0):.1f}"/>')
    if U["iyi"]:
        parca.append(f'<line class="u-iyi" x1="0" x2="{W}" y1="{Y(U["iyi"]):.1f}" y2="{Y(U["iyi"]):.1f}"/>')
    for p in yol:
        parca.append('<path class="u-cizgi" d="' + " ".join(f"{'M' if j == 0 else 'L'}{x:.1f},{y:.1f}"
                                                         for j, (x, y) in enumerate(p)) + '"/>')
    for i, h in enumerate(hs):
        if h["ort"] is not None and h["pzt"] in U["son4"]:
            parca.append(f'<circle class="u-son4" cx="{X(i):.1f}" cy="{Y(h["ort"]):.1f}" r="3.5" data-t1="{h["ort"]}"/>')
    parca.append("</svg>")
    et = "".join(f'<span class="u-et" style="top:{100 * Y(v) / H:.1f}%">{_e(sa(v / 60, 0))}</span>'
                 for v in range(adim, int(ust), adim))
    return "".join(parca) + et


def deney_html(D: dict) -> str:
    nok = "".join(f'<i class="{"d-tuttu" if x == "1" else "d-tutmadi" if x == "0" else "d-yok"}"></i>' for x in D["nokta"])
    if D["olculen"]:
        tuttu = f'<span class="d-say">{D["tuttu"]}/{D["olculen"]}</span>'
    else:
        tuttu = '<span class="d-say d-bos">—</span>'
    return (f'<li class="deney"><p class="d-ad">{_e(D["ad"])} <span>· {_e(D["aralik"])} · {_e(D["kim"])}</span></p>'
            f'<p class="d-olcu">{_e(D["olcu"])} · {_e(D["hedef_metin"])}</p>'
            f'<div class="d-satir"><span class="etiket">Tuttu mu?</span><span class="d-noktalar" role="img" '
            f'aria-label="{D["tuttu"]} gün tuttu, {D["olculen"]} gün ölçüldü">{nok or "<em>henüz gün yok</em>"}</span>{tuttu}</div>'
            f'<div class="d-satir"><span class="etiket">İşe yaradı mı?</span><span class="d-sonuc">{_e(D["sonuc"])}</span></div>'
            f'<p class="not">{_e(D["not"])}</p></li>')


def sayfa(W: dict, hareketsiz: bool = False) -> str:
    B, U = W["butce"], W["uzun"]
    nav = (f'<nav class="h-nav" aria-label="Hafta">'
           + (f'<a class="ok-dugme" href="/hafta/{W["onceki"]}" aria-label="Önceki hafta">{kabuk.SOL}</a>' if W["onceki"]
              else f'<span class="ok-dugme pasif" aria-hidden="true">{kabuk.SOL}</span>')
           + (f'<a class="ok-dugme" href="/hafta/{W["sonraki"]}" aria-label="Sonraki hafta">{kabuk.SAG}</a>' if W["sonraki"]
              else f'<span class="ok-dugme pasif" aria-hidden="true">{kabuk.SAG}</span>') + '</nav>')
    bas = (f'<div class="sayfa-bas h-bas"><div><p class="etiket">Hafta {W["no"]} · {_e(W["aralik"])} · '
           f'{_e(W["gun_metin"])}</p><h1>Bu hafta neye yetti?</h1></div>{nav}</div>')
    hk = W["hakem"]
    hakem = (f'<section class="h-hakem kart"><p class="etiket">Hakem</p>'
             + "".join(f'<p class="{"h-ilk" if i == 0 and hk["durum"] == "yazildi" else "h-sat"}">{_e(s)}</p>'
                       for i, s in enumerate(hk["satirlar"]))
             + (f'<p class="h-boyle">{_e(W["boyle"])}</p>' if W.get("boyle") else "") + '</section>')
    sa_sat = [s for s in B["satirlar"] if s["birim"] == "sa"]
    olcek = sa_sat[0]["olcek"] if sa_sat else 10
    butce_ = (f'<section class="bolum h-butce"><p class="etiket">Zaman bütçesi · sa/hafta, tek ölçek</p>'
              f'<h2 id="butce-baslik">{_e(B["baslik"])}</h2>'
              f'<ul class="b-liste">{"".join(bullet_html(s) for s in sa_sat)}</ul>'
              f'<div class="b-eksen"><span class="b-eksen-ic"><span>0</span><span>{_e(sa(olcek / 2, 0))}</span>'
              f'<span>{_e(sa(olcek, 0))}</span></span></div>'
              f'<ul class="b-liste b-pay">{"".join(bullet_html(s) for s in B["satirlar"] if s["birim"] != "sa")}</ul>'
              f'<p class="not">Çentik hedef; taralı alan tavanın üstü. Darboğaz = review payı (ayrı ölçek, %0–50). '
              f'Dolgu geçen haftanın değerinden bu haftaya kayar.'
              + (f' {_e(W["veri_notu"])}' if W.get("veri_notu") else "") + '</p></section>')
    gun_ = (f'<section class="bolum h-gunler"><p class="etiket">7 gün</p><h2>{_e(W["gunler_baslik"])}</h2>'
            f'<ol class="m-liste">{"".join(serit_mini(g, i) for i, g in enumerate(W["gunler"]))}</ol>'
            f'<div class="m-eksen"><span></span><span class="m-eksen-ic">'
            + "".join(f'<span style="left:{100 * (h - 6) / 18:.2f}%">{h:02d}</span>' for h in range(6, 25, 6))
            + '</span><span></span></div></section>')
    if U:
        uzun = (f'<section class="bolum h-uzun"><p class="etiket">Uzun vade · haftalık ortalama günlük odak</p>'
                f'<h2>{_e(U["cumle"])}</h2><div class="uzun-cizim">{uzun_svg(U)}'
                + (f'<span class="u-iyi-et">iyi dönem ({_e(U["iyi_ad"])}) {_e(bicim.sure(U["iyi"]))}</span>' if U["iyi"] else "")
                + f'</div><p class="not">Son {len(U["haftalar"])} hafta; PC olan günler. Koyu noktalar başlıktaki 4 hafta.</p></section>')
    else:
        uzun = '<section class="bolum h-uzun"><p class="etiket">Uzun vade</p><p class="not">Yeterli hafta yok.</p></section>'
    den = (f'<section class="bolum h-deney"><p class="etiket">Deneyler · {_e(aralik_metin(DENEY_BAS, DENEY_BIT))}</p>'
           f'<h2>{len(W["deneyler"])} deney sürüyor</h2>'
           f'<ul class="d-liste">{"".join(deney_html(d) for d in W["deneyler"])}</ul></section>')
    govde = (f'<main class="sutun hafta3">{bas}{hakem}{butce_}{gun_}{uzun}{den}'
             f'<footer class="alt-not-sade"><a href="/?eski=1">Eski Özet</a>'
             f'{" · <span class=cip>Örnek veri</span>" if W["sentetik"] else ""}</footer></main>')
    return kabuk.sayfa(f"Hafta {W['no']} · CFV", govde, "hafta", css=("hafta.css",), sentetik=W["sentetik"],
                       sinif="hareketsiz" if hareketsiz else "")


KAROLAR = (
    ("/zaman", "Arşiv", "Zaman çizgisi: fotoğraflar, takvim, kişiler", '<path d="M3 12h18M7 8v8M12 6v12M17 9v6"/>'),
    ("/veri", "Kaynaklar", "Elimizdeki bütün veri: sayılar, tarihler, kaynaklar", '<ellipse cx="12" cy="6" rx="7" ry="3"/>'
     '<path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3"/>'),
    ("/ayrinti/bugun-model-vs-ben.html", "Model", "Bugün: model ne dedi, sen ne yaptın",
     '<path d="M3 18l5-6 4 3 8-9"/><circle cx="20" cy="6" r="1.5"/>'),
    ("/ayrinti/boyle-devam-edersen.html", "Gidiş", "Böyle devam edersen hedefler nereye varır", '<path d="M4 19h16M6 15l4-4 3 3 5-6"/>'),
    ("/zaman#eslesmeler", "Eşleşmeler", "Aynı kişi mi? Bekleyen kararlar", '<circle cx="8" cy="9" r="3"/><circle cx="16" cy="9" r="3"/>'
     '<path d="M3 19c.8-3 2.8-4.5 5-4.5s4.2 1.5 5 4.5M11 19c.8-3 2.8-4.5 5-4.5s4.2 1.5 5 4.5"/>'),
    ("/?eski=1", "Eski Özet", "Önceki ana sayfa · 3 hafta açık", '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 9h8M8 13h8M8 17h5"/>'),
)


def kesif(sentetik: bool, gercek_acik: bool) -> str:
    karo = "".join(f'<a class="karo" href="{h}"><svg viewBox="0 0 24 24" aria-hidden="true">{ik}</svg><b>{_e(ad)}</b>'
                   f'<span>{_e(ac)}</span></a>' for h, ad, ac, ik in KAROLAR)
    govde = (f'<main class="sutun"><div class="sayfa-bas"><h1>Keşif</h1><p>Bütün veri ve ayrıntı burada. '
             f'Bulgu akışı Faz 4’te gelir.</p></div><div class="karolar">{karo}</div>'
             f'{"<p class=not>Örnek veri modunda Kaynaklar, Model ve Gidiş kapalıdır.</p>" if sentetik or not gercek_acik else ""}'
             f'</main>')
    return kabuk.sayfa("Keşif · CFV", govde, "kesif", sentetik=sentetik)
