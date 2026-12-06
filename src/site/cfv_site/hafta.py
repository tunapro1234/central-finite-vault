"""Hafta (/hafta, /hafta/<yıl>-W<n>). Keşif ayrı modülde (kesif.py).

Hafta, sadelik RAPOR §3.4: 3 bölge, ayrı panel yok.
1) Başlık cümlesi (H1): hedef sayımı + en büyük açık ("böyle giderse" açık haftada).
2) Tek hedef tablosu: her satır bu hafta bullet'ı + 12 haftalık kıvılcım (hedef kesik çizgi, son nokta accent) + değer
   + durum. İlk GORUNEN hedef ve ana deney görünür; kalanlar aynı tablonun "Diğer" katında.
3) 7 gün tablosu: gün · mini şerit · odak · normale göre kelime.

Ölçüm hakem ile aynı (ozet.hedef_listesi → hakem.olc; saatler haftalık eşdeğer). Sağlık verisi yok.
Gerçek kipte okunanlar salt okunur: hakem kaynakları (ozet.gercek_V), verim/mola.tsv (YALNIZ tarih, dilim, dk),
kokpit.gecmis_gunler (gün tipi + saatlik odak), nginx erişim kaydı (YALNIZ sabah slayt dakikası sayısı; IP/UA saklanmaz).
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import os
import random
import re
from pathlib import Path

from cfv.timeutil import DEFAULT_TZ
from cfv_site import bicim, kabuk

NB = bicim.NB
HAFTA_ILK = dt.date(2026, 8, 3)               # veri başlangıcının haftası (Pzt)
SERI_HAFTA = 12
GORUNEN = 5                                    # kıvılcım tablosu ≤ 5 hedef satırı (RAPOR §3.6 kural 4)
HAFTA_RE = re.compile(r"^(\d{4})-W(\d{2})$")

DENEY_BAS, DENEY_BIT = dt.date(2026, 12, 4), dt.date(2026, 12, 17)
# ilk deney ana satırdır; diğerleri "Diğer" katında
DENEYLER = (
    {"kod": "ogle", "ad": "Öğle molası ≤ 40 dk", "kim": "ev günleri"},
    {"kod": "ders", "ad": "Ders ≥ 45 dk", "kim": "her gün"},
    {"kod": "yol", "ad": "Gidiş yolu = ders", "kim": "okul günleri"},
)
OGLE_ESIK, OGLE_DILIM, MOLA_EN_KISA = 40, "12-15", 10
DERS_ESIK = 45
# Deney 1 (yon/hedefler-v2-oneri.md): okul günü gidişte ≥ 20 dk slayt. Ölçü nginx erişim kaydından (salt okunur):
# slayt destesi açılışı ya da kullanım olayı (POST /api/e) olan dakika sayısı, sabah yol penceresinde. IP/UA saklanmaz.
YOL_ESIK, YOL_PENCERE = 20, ("06:30", "09:30")
NGINX_KAYIT = "/var/log/nginx/access.log"
SLAYT_KOK = "/srv/slide/yayin"
KISA = {"ustunde": "üstünde", "normalde": "normalde", "altinda": "altında", "bilinmiyor": "normal yok"}


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def kisa_tarih(g: dt.date) -> str:
    return f"{g.day} {bicim.AY[g.month - 1]}"


def aralik_metin(a: dt.date, b: dt.date) -> str:
    return f"{a.day}–{b.day} {bicim.AY[b.month - 1]}" if a.month == b.month else f"{kisa_tarih(a)} – {kisa_tarih(b)}"


def tr_kucuk(s: str) -> str:
    return s.replace("I", "ı").replace("İ", "i").lower()


# ------------------------------------------------------------------------------------------- hafta
def hafta_pzt(etiket_: str | None, bugun: dt.date) -> dt.date:
    """'2026-W49' → o haftanın Pazartesi'si; None → bu hafta. Gelecek / veri öncesi hafta ValueError."""
    if not etiket_:
        return bugun - dt.timedelta(days=bugun.weekday())
    m = HAFTA_RE.match(etiket_)
    if not m:
        raise ValueError("hafta")
    pzt = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    if pzt > bugun or pzt < HAFTA_ILK:
        raise ValueError("hafta aralık dışı")
    return pzt


def etiket(pzt: dt.date) -> str:
    y, w, _ = pzt.isocalendar()
    return f"{y}-W{w:02d}"


def _gunler(pzt: dt.date) -> list[dt.date]:
    return [pzt + dt.timedelta(days=i) for i in range(7)]


# ------------------------------------------------------------------------------------------- hedefler
def _hedefler_gercek(pzt: dt.date, bugun: dt.date) -> tuple[list[dict], int]:
    """Bu haftanın hedefleri + her hedefe 12 haftalık seri (eskiden yeniye, son = bu hafta)."""
    from cfv_site import ozet
    V = ozet.gercek_V(bugun)
    tanim = ozet.hedef_tanimlari()
    hd, b = ozet.hedef_listesi(V, tanim, _gunler(pzt), bugun)
    seri: dict[str, list] = {x["olcu"]: [] for x in hd}
    for k in range(SERI_HAFTA - 1, 0, -1):
        a = pzt - dt.timedelta(weeks=k)
        if a < HAFTA_ILK:
            for o in seri:
                seri[o].append(None)
            continue
        hk, _ = ozet.hedef_listesi(V, tanim, _gunler(a), bugun)
        for x in hk:
            seri[x["olcu"]].append(x["deger"])
    for x in hd:
        x["seri"] = seri[x["olcu"]] + [x["deger"]]
    return hd, b["_n"].get("zihin", 0)


def _sent_deger(x: dict, a: dt.date, bu_pzt: dt.date) -> float | None:
    """Örnek veri: bu haftanın değerine son 3 haftada yaklaşan, haftadan tohumlu seri (gerçek veriyle bağı yok)."""
    if a == bu_pzt:
        return x["deger"]
    k = (bu_pzt - a).days // 7
    r = random.Random(f"{x['olcu']}-{a.isoformat()}")
    taban = x["taban"] if x["taban"] is not None else x["deger"]
    v = taban * (0.8 + 0.4 * r.random())
    if k <= 3:
        v += (x["deger"] - v) * (4 - k) / 4
    return round(v, 3)


def _hedefler_sentetik(simdi: dt.datetime, pzt: dt.date) -> tuple[list[dict], int]:
    from cfv import hakem
    from cfv_site import ozet
    bugun = simdi.date()
    bu_pzt = bugun - dt.timedelta(days=bugun.weekday())
    temel = ozet.sentetik_topla(simdi)["hedefler"]
    out = []
    for x in temel:
        seri = [None if (a := pzt - dt.timedelta(weeks=k)) < HAFTA_ILK else _sent_deger(x, a, bu_pzt)
                for k in range(SERI_HAFTA - 1, -1, -1)]
        y = hakem.hedef_durumu({"ad": x["ad"], "olcu": x["olcu"], "taban": x["taban"], "hedef": x["hedef"],
                                "yon": x["yon"]}, seri[-1])
        y["metin"], y["hedef_metin"] = ozet.bicim(x["olcu"], seri[-1]), ozet.bicim(x["olcu"], x["hedef"])
        y["seri"] = seri
        out.append(y)
    gun = 7 if pzt < bu_pzt else bugun.weekday() + 1
    return out, gun


def baslik(hd: list[dict], acik: bool, veri_gun: int) -> str:
    """H1: '7 hedefin 2'si hedefte, 4'ü ilerliyor. Böyle giderse ders haftayı 2,4 sa ile kapatır (hedef 5 sa).'"""
    from cfv_site import ozet
    if not hd:
        return "Hedef dosyası yok."
    if not veri_gun or all(x["deger"] is None for x in hd):
        return "Bu hafta için henüz veri yok." if acik else "Bu hafta için veri yok."
    s1 = ozet.baslik_hedef(hd).removeprefix("Bu hafta ")
    s1 = s1[0].upper() + s1[1:]
    acikta = sorted((x for x in hd if x["durum"] in ("geride", "sınır aşıldı")),
                    key=lambda x: (x["durum"] != "sınır aşıldı", x["ilerleme"] if x["ilerleme"] is not None else 0))
    if not acikta:
        return s1 + (" Böyle giderse hepsi yerinde." if acik else "")
    x = acikta[0]
    kisa = {k: re.sub(r"(sa|gün)/hf$", r"\1", x[k].replace(NB, " ")).replace(",0 ", " ") for k in ("metin", "hedef_metin")}
    ad = tr_kucuk(re.sub(r"\s*\(.*?\)", "", x["ad"]))
    sinir = "tavan" if x["yon"] in ("azalt", "sinir") else "hedef"
    if acik:
        return f"{s1} Böyle giderse {ad} haftayı {kisa['metin']} ile kapatır ({sinir} {kisa['hedef_metin']})."
    return f"{s1} En büyük açık {ad}: {kisa['metin']} ({sinir} {kisa['hedef_metin']})."


# ------------------------------------------------------------------------------------------- deneyler
def _tsv(p: Path, sutunlar: tuple[str, ...]) -> list[dict]:
    """Yalnız istenen sütunlar okunur (diğerleri bellekte bile tutulmaz)."""
    if not p.is_file():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        return [{k: r.get(k) for k in sutunlar} for r in csv.DictReader(f, delimiter="\t")]


def _sayi(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def ogle_molalari() -> dict[str, float]:
    """Gün → 12–15 arası 10 dk'yı aşan en uzun PC molası (dk). mola.tsv'den YALNIZ tarih, dilim, dk."""
    from cfv_site import gelecek as gl
    out: dict[str, float] = {}
    for r in _tsv(gl.verim_dir() / "mola.tsv", ("tarih", "dilim", "dk")):
        dk = _sayi(r["dk"])
        if r["tarih"] and r["dilim"] == OGLE_DILIM and dk is not None and dk > MOLA_EN_KISA:
            out[r["tarih"]] = max(out.get(r["tarih"], 0.0), dk)
    return out


_KAYIT_RE = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "(GET|POST) (\S+)[^"]*" (\d{3}) \S+ "[^"]*" "([^"]*)"')
_BOT_RE = re.compile(r"bot|crawl|spider|slurp|curl|wget|python|httpx|go-http|headless|playwright|puppeteer|"
                     r"preview|monitor|uptime|scan", re.I)
_CIHAZ_RE = re.compile(r"iPhone|iPad|Android|Macintosh|Windows NT|X11; Linux")
_DESTE_RE = re.compile(r"^[a-z0-9]{12}$")


def _gercek_ziyaretci(ip: str, ua: str) -> bool:
    """Bot, tarayıcı otomasyonu ve sunucunun kendi istekleri (yerel/özel ağ) sayılmaz."""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback) and bool(_CIHAZ_RE.search(ua)) and not _BOT_RE.search(ua)


_dosya_onbellek: dict[tuple, dict[str, set[str]]] = {}
_yol_onbellek: dict = {}
YOL_TTL = 600


def _kayit_dosyasi(p: str, on: re.Pattern, desteler: set[str]) -> dict[str, set[str]]:
    """Tek kayıt dosyası → gün → sabah penceresinde slayt etkinliği olan dakikalar ("HH:MM")."""
    import gzip
    p0, p1 = YOL_PENCERE
    out: dict[str, set[str]] = {}
    op = gzip.open if p.endswith(".gz") else open
    try:
        with op(p, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not on.search(line):
                    continue
                m = _KAYIT_RE.match(line)
                if not m:
                    continue
                ip, ts, yontem, yol, durum, ua = m.groups()
                parca = yol.split("?", 1)[0].strip("/").split("/", 1)[0]
                if not ((yontem == "POST" and yol == "/api/e") or (yontem == "GET" and parca in desteler)):
                    continue
                if not durum.startswith(("2", "3")) or not _gercek_ziyaretci(ip, ua):
                    continue
                try:
                    t = dt.datetime.strptime(ts, "%d/%b/%Y:%H:%M:%S %z").astimezone(DEFAULT_TZ)
                except ValueError:
                    continue
                hm = t.strftime("%H:%M")
                if p0 <= hm < p1:
                    out.setdefault(t.date().isoformat(), set()).add(hm)
    except OSError:
        pass
    return out


def slayt_dakikalari(bas: dt.date, kayit: str | None = None, kok: str | None = None) -> dict[str, int]:
    """Gün → sabah yol penceresinde slayt etkinliği olan dakika sayısı (yalnız sayı; IP, UA, yol bellekte kalır).
    Etkinlik: slide.tunapro.xyz destesi açılışı (GET /<12 karakter deste>/) ya da izleyicinin olay gönderimi
    (POST /api/e, sayfa görünürken ~10 sn'de bir). Yalnız bas'tan sonra değişmiş kayıt dosyaları okunur;
    dönmüş (değişmeyen) dosyalar dosya başına, sonuç 10 dk önbellekte."""
    import glob
    import time
    kayit = kayit or os.environ.get("CFV_SITE_NGINX_KAYIT", NGINX_KAYIT)
    kok = kok or os.environ.get("CFV_SITE_SLAYT_KOK", SLAYT_KOK)
    anahtar = (bas, kayit, kok)
    if _yol_onbellek.get("anahtar") == anahtar and time.monotonic() - _yol_onbellek["t"] < YOL_TTL:
        return _yol_onbellek["deger"]
    try:
        desteler = {d for d in os.listdir(kok) if _DESTE_RE.match(d)}
    except OSError:
        desteler = set()
    on = re.compile("|".join([re.escape('"POST /api/e ')] + [re.escape(f" /{d}") for d in sorted(desteler)]))
    esik = dt.datetime.combine(bas, dt.time(), DEFAULT_TZ).timestamp()
    dakika: dict[str, set[str]] = {}
    for p in sorted(glob.glob(kayit + "*")):
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_mtime < esik:
            continue
        k = (p, st.st_mtime_ns, st.st_size, frozenset(desteler))
        if k not in _dosya_onbellek:
            _dosya_onbellek[k] = _kayit_dosyasi(p, on, desteler)
        for g, v in _dosya_onbellek[k].items():
            if g >= bas.isoformat():
                dakika.setdefault(g, set()).update(v)
    canli = {(p, a, b, c) for p, a, b, c in _dosya_onbellek if os.path.exists(p)}
    for k in [k for k in _dosya_onbellek if k not in canli or (k[0] == kayit and k[1:3] != _son_imza(kayit))]:
        del _dosya_onbellek[k]
    out = {g: len(v) for g, v in dakika.items()}
    _yol_onbellek.update(anahtar=anahtar, t=time.monotonic(), deger=out)
    return out


def _son_imza(p: str) -> tuple:
    try:
        st = os.stat(p)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return ()


def deneyler(bugun: dt.date, tip: dict[str, str], ogle: dict[str, float], ders: dict[str, float],
             yol: dict[str, int] | None = None) -> list[dict]:
    """Her deney: bugüne kadarki (bugün hariç) uygun günlerde tuttu/tutmadı/veri yok noktaları."""
    bit = min(DENEY_BIT, bugun - dt.timedelta(days=1))
    gunler = [DENEY_BAS + dt.timedelta(days=i) for i in range((bit - DENEY_BAS).days + 1)] if bit >= DENEY_BAS else []
    out = []
    for D in DENEYLER:
        nokta: list[str] = []          # "1" tuttu · "0" tutmadı · "-" veri yok
        if D["kod"] == "ogle":
            for g in gunler:
                if tip.get(g.isoformat(), "hafta sonu" if g.weekday() >= 5 else "ev hafta içi") != "ev hafta içi":
                    continue
                v = ogle.get(g.isoformat())
                nokta.append("-" if v is None else "1" if v <= OGLE_ESIK else "0")
        elif D["kod"] == "ders":
            for g in gunler:
                v = ders.get(g.isoformat())
                nokta.append("-" if v is None else "1" if v >= DERS_ESIK else "0")
        else:                          # yol: kayıt varsa slaytsız gün de ölçülmüş sayılır (0 dk = tutmadı)
            for g in gunler:
                if tip.get(g.isoformat()) != "okul günü":
                    continue
                nokta.append("-" if yol is None else "1" if yol.get(g.isoformat(), 0) >= YOL_ESIK else "0")
        olculen = sum(1 for n in nokta if n != "-")
        out.append({**D, "aralik": aralik_metin(DENEY_BAS, DENEY_BIT), "nokta": nokta, "tuttu": nokta.count("1"),
                    "olculen": olculen, "suruyor": bugun <= DENEY_BIT,
                    "sonuc": f"sonuç {kisa_tarih(DENEY_BIT + dt.timedelta(days=1))}" if bugun <= DENEY_BIT else "bitti",
                    "olcu_yok": D["kod"] == "yol" and yol is None})
    return out


def _deney_kaynak(sentetik: bool, bugun: dt.date, tip: dict[str, str]) -> tuple[dict, dict, dict | None]:
    if sentetik:
        ogle, ders, yol = {}, {}, {}
        g = DENEY_BAS
        while g < bugun:
            r = random.Random(f"deney-{g.isoformat()}")
            ogle[g.isoformat()] = round(max(12.0, r.gauss(36, 9)))
            ders[g.isoformat()] = round(max(0.0, r.gauss(52, 20)))
            yol[g.isoformat()] = round(max(0.0, r.gauss(22, 12)))
            g += dt.timedelta(days=1)
        return ogle, ders, yol
    from cfv_site import ozet
    V = ozet.gercek_V(bugun)
    Z, zs = V["zihin"], V["zihin_son"]
    ders = {g: z.get("ders", 0.0) + z.get("ogrenme", 0.0) for g, z in Z.items()
            if zs and g <= zs and g >= DENEY_BAS.isoformat()}
    try:
        yol = slayt_dakikalari(DENEY_BAS) if os.access(os.environ.get("CFV_SITE_NGINX_KAYIT", NGINX_KAYIT), os.R_OK) else None
    except Exception:  # noqa: BLE001 — kayıt okunamazsa deney "ölçü yok" kalır
        yol = None
    return ogle_molalari(), ders, yol


# ------------------------------------------------------------------------------------------- 7 gün
def yedi_gun(simdi: dt.datetime, pzt: dt.date, sentetik: bool, store=None) -> tuple[list[dict], dict[str, str]]:
    from cfv_site import kokpit
    bugun = simdi.date()
    ref = min(pzt + dt.timedelta(days=7), bugun)
    gecmis = kokpit._gecmis_sentetik(ref) if sentetik else kokpit.gecmis_gunler(ref)
    tip = {p["gun"]: p["tip"] for p in gecmis}
    out = []
    for i, g in enumerate(_gunler(pzt)):
        x = {"g": g.isoformat(), "ad": bicim.GUN[i], "tarih": kisa_tarih(g), "tip": tip.get(g.isoformat()),
             "tur": "gelecek" if g > bugun else "bugun" if g == bugun else "gecti", "odak": None, "saatlik": None,
             "kelime": ""}
        if x["tur"] == "gecti":
            d = kokpit._dun(g + dt.timedelta(days=1), gecmis, sentetik)
            if d:
                x.update(odak=d["odak"], saatlik=d["saatlik"], kelime=KISA.get(d["durum"], d["durum_ad"]))
            else:
                x["kelime"] = "kayıt yok"
        elif x["tur"] == "bugun":
            try:
                K = kokpit.topla(simdi, sentetik, store=store, gun=g)
                e = kokpit.egri_bloklardan(K["serit"]["bloklar"])
                x.update(odak=K["odak"], saatlik=[round(e[h + 1] - e[h], 1) for h in range(24)],
                         kelime=f"şimdilik {KISA.get(K['durum'], K['durum_ad'])}", tip=K.get("tip"))
            except Exception:  # noqa: BLE001  bugünün verisi okunamazsa hafta yine açılır
                x["kelime"] = "okunamadı"
        out.append(x)
    return out, tip


# ------------------------------------------------------------------------------------------- topla
def topla(simdi: dt.datetime | None = None, sentetik: bool = True, store=None, hafta: str | None = None) -> dict:
    simdi = simdi or dt.datetime.now(DEFAULT_TZ)
    bugun = simdi.date()
    pzt = hafta_pzt(hafta, bugun)
    paz = pzt + dt.timedelta(days=6)
    acik = paz >= bugun
    gecen = (min(paz, bugun) - pzt).days + 1
    hd, veri_gun = _hedefler_sentetik(simdi, pzt) if sentetik else _hedefler_gercek(pzt, bugun)
    gunler, tip = yedi_gun(simdi, pzt, sentetik, store)
    den = []
    if pzt <= DENEY_BIT and paz >= DENEY_BAS:
        if not sentetik:
            from cfv_site import kokpit
            tip = {p["gun"]: p["tip"] for p in kokpit.gecmis_gunler(bugun)} | tip
        den = deneyler(bugun, tip, *_deney_kaynak(sentetik, bugun, tip))
    odak_top = sum(x["odak"] or 0 for x in gunler)
    once = pzt - dt.timedelta(days=7)
    return {"etiket": etiket(pzt), "no": pzt.isocalendar()[1], "pzt": pzt.isoformat(), "aralik": aralik_metin(pzt, paz),
            "acik": acik, "gun_metin": f"{gecen}/7 gün", "veri_gun": veri_gun, "sentetik": sentetik,
            "onceki": f"/hafta/{etiket(once)}" if once >= HAFTA_ILK else None,
            "sonraki": None if acik else ("/hafta" if pzt + dt.timedelta(days=7) > bugun - dt.timedelta(days=7)
                                          else f"/hafta/{etiket(pzt + dt.timedelta(days=7))}"),
            "baslik": baslik(hd, acik, veri_gun), "hakem": hakem_satiri(pzt, bugun, sentetik),
            "hedefler": hd, "deneyler": den,
            "gunler": gunler, "odak_top": odak_top}


HAKEM_SATIR = re.compile(r"^([123])\.\s+\*\*[^*\n]*\*\*\s*(.+)$", re.M)
HAKEM_SIRA = ("3", "2", "1")   # önce öneri (iş verir), yoksa çelişki, o da yoksa zaman (cfv-main, 6 Ara)   # "1. **Zaman nereye gitti?** …"
HAKEM_ONERI = "Haftada 2 akşam 19:00–20:00 öğreten bir agentla soru-cevap bloğu ayır."
HAKEM_SENT = "Agent dikkati 31,5 sa/hf (önceki 4 hf 28,0 sa/hf): üretim %41, operasyon %22, ders+öğrenme %12, meta %9."


def hakem_cumlesi(metin: str) -> str | None:
    """Hakem md'sinden tek cümle: 3. madde (öneri), yoksa 2., o da yoksa 1. maddenin ilk cümlesi (markdown işaretsiz,
    ≤ 240 harf). Sağlık sözcüğü geçen madde atlanır; hiçbiri uygun değilse None."""
    from cfv_site.data import saglik_basligi
    maddeler: dict[str, str] = {}
    for m in HAKEM_SATIR.finditer(metin or ""):
        maddeler.setdefault(m.group(1), m.group(2))                       # ilk 1./2./3. hüküm satırları
    for no in HAKEM_SIRA:
        s = re.sub(r"[*_`#]", "", maddeler.get(no, "")).strip()
        c = re.match(r"(.+?[.!?])(?=\s|$)", s)
        s = re.sub(r"^\[\d+/\d+ gün\]\s*", "", (c.group(1) if c else s)[:240].strip())   # kapsam etiketi başlıkta var
        if s and not saglik_basligi(s):
            return s
    return None


PAY_LISTESI = re.compile(r"(.+?):\s*([^,:]+?%\s?[\d,]+)(?:,\s*[^,:]+?%\s?[\d,]+)+(?:\s*\([^)]*\))?\.$")


def hakem_kisa(s: str) -> str:
    """Tek satırlık gösterim: "X (önceki …): a %23, b %21, …" pay listesini en büyük paya indirir (hakem listeyi büyükten
    küçüğe yazar). Liste değilse cümle olduğu gibi kalır; tam cümle ipucunda durur."""
    m = PAY_LISTESI.match(s)
    return f"{m.group(1)}; en büyük pay {m.group(2).strip()}." if m else s


def hakem_satiri(pzt: dt.date, bugun: dt.date, sentetik: bool) -> dict | None:
    """Gösterilen haftanın hakem cümlesi; açık haftada henüz yoksa geçen haftanınki. Dosya yoksa None (hiçbir şey
    gösterilmez). Gerçek kip: <CFV_DATA>/processed/hakem/<YYYY-Www>.md salt okunur. Sentetik: uydurma cümle."""
    adaylar = [(pzt, False)]
    if pzt + dt.timedelta(days=6) >= bugun:
        adaylar.append((pzt - dt.timedelta(days=7), True))
    for p, gecen in adaylar:
        if sentetik:
            metin = (f"1. **Zaman nereye gitti?** {HAKEM_SENT}\n3. **Gelecek hafta tek öneri:** {HAKEM_ONERI}\n"
                     if p + dt.timedelta(days=6) < bugun else "")
        else:
            from cfv import db
            try:
                metin = (db.data_dir() / "processed" / "hakem" / f"{etiket(p)}.md").read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                metin = ""
        c = hakem_cumlesi(metin)
        if c:
            return {"metin": hakem_kisa(c), "tam": c, "gecen": gecen}
    return None


# ------------------------------------------------------------------------------------------- HTML
def kivilcim(seri: list, hedef: float | None, W: int = 84, H: int = 22) -> str:
    """12 haftalık kıvılcım: 0 tabanlı; hedef kesik çizgi; son nokta accent. Kayıt olmayan hafta çizgiyi keser."""
    vals = [v for v in seri if v is not None]
    if not vals:
        return f'<svg class="m-kiv" viewBox="0 0 {W} {H}" preserveAspectRatio="none"></svg>'
    ust = max(vals + [hedef or 0]) * 1.12 or 1
    n = len(seri)

    def X(i):
        return 3 + i * (W - 6) / max(1, n - 1)

    def Y(v):
        return H - 2 - v / ust * (H - 5)

    p = [f'<svg class="m-kiv" viewBox="0 0 {W} {H}" preserveAspectRatio="none">']
    if hedef:
        p.append(f'<path class="k-hedef" d="M0 {Y(hedef):.1f}H{W}"/>')
    yol, parca = [], []
    for i, v in enumerate(seri):
        if v is None:
            if parca:
                yol.append(parca)
            parca = []
            continue
        parca.append(f"{'M' if not parca else 'L'}{X(i):.1f} {Y(v):.1f}")
    if parca:
        yol.append(parca)
    p += [f'<path class="k-cizgi" d="{"".join(y)}"/>' for y in yol if len(y) > 1]
    if seri[-1] is not None:
        p.append(f'<path class="k-son" d="M{X(n - 1):.1f} {Y(seri[-1]):.1f}h0"/>')
    p.append("</svg>")
    return "".join(p)


def _sifirsiz(s: str) -> str:
    return s[:-2] if s.endswith(",0") else s


def _deger(x: dict) -> str:
    """'2,4 / 5 sa' · '%17 / %18' · '3 / 4 gün' (birim bir kez)."""
    if x["deger"] is None:
        return "—"
    a, b = x["metin"].replace(NB, " "), x["hedef_metin"].replace(NB, " ")
    pa, pb = a.rsplit(" ", 1), b.rsplit(" ", 1)
    if len(pa) == 2 and len(pb) == 2 and pa[1] == pb[1]:
        birim = pb[1].split("/")[0]
        return _e(f"{_sifirsiz(pa[0])} / {_sifirsiz(pb[0])}{NB}{birim}")
    return _e(f"{a} / {b}")


DURUM_SINIF = {"hedefte": "iyi", "sınırda": "iyi", "ilerliyor": "orta", "geride": "kotu", "sınır aşıldı": "kotu",
               "veri yok": "yok"}


def hedef_satir(x: dict) -> str:
    from cfv import hakem
    from cfv_site import kokpit, ozet
    tur = hakem.OLCULER.get(x["olcu"], ("", "sa", False))[1]
    alt = ("haftalık " if tur in ("sa", "gun", "adet") else "günlük " if tur == "dkgun" else "") + (
        "tavan" if x["yon"] in ("azalt", "sinir") else "hedef")
    v = x["deger"]
    bul = (kokpit._mini_bullet(v, x["taban"], x["hedef"]) if v is not None and x["hedef"]
           else '<span class="m-bullet"></span>')
    cizim = f'<span class="m-cift">{bul}{kivilcim(x["seri"], x["hedef"])}</span>'
    ad = re.sub(r"\s*\((sınır)\)", "", x["ad"])
    asti = ozet.tavan_asti(x["durum"], x["yon"])
    s = kokpit._t_satir(ad, alt, cizim, _deger(x), ozet.durum_ad(x["durum"], x["yon"]), sinif=" t-asti" if asti else "")
    nok = f'<i class="nokta d-{"asti" if asti else DURUM_SINIF.get(x["durum"], "yok")}" aria-hidden="true"></i>'
    return s.replace('<span class="t-ad">', f'<span class="t-ad">{nok}', 1)


def deney_satir(D: dict) -> str:
    from cfv_site import kokpit
    nok = "".join(f'<i class="{"n1" if n == "1" else "n0" if n == "0" else "ny"}"></i>' for n in D["nokta"])
    if D["suruyor"]:
        nok += '<i class="nsonra"></i>'
    cizim = f'<span class="m-deney">{nok}</span>'
    deger = "ölçü yok" if D["olcu_yok"] else (f"{D['tuttu']} / {D['olculen']}{NB}tuttu" if D["olculen"] else "—")
    return kokpit._t_satir(D["ad"], f"deney · {D['aralik']}", cizim, _e(deger), D["sonuc"], sinif=" t-deney")


def gun_olcek(gunler: list[dict]) -> float:
    """7 gün şeritlerinin ortak ölçeği: haftanın en yoğun saati (06–24)."""
    return max([v for x in gunler if x["saatlik"] for v in x["saatlik"][6:]] + [1.0])


def gun_satir(x: dict, mx: float | None = None) -> str:
    from cfv_site import kokpit
    alt = x["tarih"] + (" · okul" if x["tip"] == "okul günü" else "")
    if x["tur"] == "bugun":
        alt = "bugün"
    cizim = kokpit._mini_gun(x["saatlik"], mx) if x["saatlik"] else '<span class="m-gun m-bos"></span>'
    deger = _e(bicim.sure(x["odak"])) if x["odak"] is not None else "—"
    href = None if x["tur"] == "gelecek" else "/" if x["tur"] == "bugun" else f"/gun/{x['g']}"
    return kokpit._t_satir(x["ad"], alt, cizim, deger, x["kelime"], href=href,
                           sinif=" t-bugun" if x["tur"] == "bugun" else "")


def gorunen_ayir(hd: list[dict], sentetik: bool) -> tuple[list[dict], list[dict]]:
    """Ayarlar'da seçilen hedefler (seçim sırasıyla) görünür; seçim yoksa hedefler.json'daki ilk GORUNEN."""
    from cfv_site import ayarlar
    sec = [o for o in ayarlar.oku(sentetik)["hafta_hedef"] if any(x["olcu"] == o for x in hd)]
    if not sec:
        return hd[:GORUNEN], hd[GORUNEN:]
    gor = [next(x for x in hd if x["olcu"] == o) for o in sec]
    return gor, [x for x in hd if x["olcu"] not in sec]


def sayfa(W: dict) -> str:
    nav = ('<nav class="h-nav" aria-label="Hafta">'
           + (f'<a class="ok-dugme" href="{W["onceki"]}" aria-label="Önceki hafta">{kabuk.SOL}</a>' if W["onceki"]
              else f'<span class="ok-dugme pasif" aria-hidden="true">{kabuk.SOL}</span>')
           + (f'<a class="ok-dugme" href="{W["sonraki"]}" aria-label="Sonraki hafta">{kabuk.SAG}</a>' if W["sonraki"]
              else f'<span class="ok-dugme pasif" aria-hidden="true">{kabuk.SAG}</span>') + '</nav>')
    hd, den = W["hedefler"], W["deneyler"]
    gor, diger = gorunen_ayir(hd, W["sentetik"])
    satir = [hedef_satir(x) for x in gor] + ([deney_satir(den[0])] if den else [])
    d_satir = [hedef_satir(x) for x in diger] + [deney_satir(d) for d in den[1:]]
    if d_satir:
        ozet_ = " · ".join(p for p in (f"{len(diger)} hedef" if diger else "",
                                       f"{len(den) - 1} deney" if len(den) > 1 else "") if p)
        satir.append(f'<details class="t-daha"><summary class="t-satir t-ozet"><span class="t-ad">Diğer'
                     f'<small>{_e(ozet_)}</small></span><span class="t-gr"></span><span class="t-dg"></span>'
                     f'<span class="t-ac"></span><svg class="ok" viewBox="0 0 16 16" aria-hidden="true">'
                     f'<path d="M3 6l5 5 5-5"/></svg></summary>{"".join(d_satir)}</details>')
    hedef_ = (f'<section class="tablo h-hedef"><p class="etiket">Hedefler · bu hafta ve son {SERI_HAFTA} hafta</p>'
              + ("".join(satir) if hd else '<p class="not">Hedef dosyası yok.</p>')
              + ('<p class="t-duzenle"><a href="/ayarlar#hafta_hedef">hedefleri düzenle</a></p>' if hd and W["acik"] else "")
              + '</section>')
    gun_ = (f'<section class="tablo h-gun"><p class="etiket">7 gün · toplam {_e(bicim.sure(W["odak_top"]))} odak</p>'
            + "".join(gun_satir(x, gun_olcek(W["gunler"])) for x in W["gunler"]) + '</section>')
    hk = W.get("hakem")
    hakem_ = (f'<p class="h-hakem" title="{_e(hk.get("tam", hk["metin"]))}"><span class="h-hakem-et">Hakem'
              f'{" · geçen hafta" if hk["gecen"] else ""}</span> {_e(hk["metin"])}</p>' if hk else "")
    govde = (f'<main class="sutun hafta"><div class="h-bas"><p class="h-ust">Hafta {W["no"]} · {_e(W["aralik"])}'
             f' · {_e(W["gun_metin"])}</p>{nav}</div><h1 class="h-baslik">{_e(W["baslik"])}</h1>'
             f'{hakem_}{hedef_}{gun_}</main>')
    return kabuk.sayfa(f"Hafta {W['no']} · CFV", govde, "hafta", css=("tablo.css", "hafta.css"),
                       sentetik=W["sentetik"])
