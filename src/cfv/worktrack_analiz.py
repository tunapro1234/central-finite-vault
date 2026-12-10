"""Worktrack analizi: ham kopyalardan (raw/worktrack) PC kullanım tabloları → data/processed/worktrack/.

    python -m cfv.worktrack_analiz [--dry-run]     (akis.gunluk gece turunun sonunda; saniyeler sürer)

Çıktılar (TSV, UTF-8; HAM PENCERE BAŞLIĞI YOK, yalnız kategori):
  gunluk.tsv           gün başına aktif dk, ilk/son kullanım, oturum, uygulama geçişi, odak bloğu, work-mode, gece,
                       dikkat dağıtan dk, en çok 3 kategori
  kategori_gunluk.tsv  gün × kategori dk
  haftalik.tsv         ISO hafta × kategori dk + pay
  saat_gun.tsv         haftanın günü × saat: toplam dk, o haftagününün veri günü başına ortalama dk
  odak_bloklari.tsv    tespit edilen odak blokları + work-mode blokları (örtüşme dk)
  gece.tsv             00–06 kullanımı; gece, önceki günün tarihiyle anılır; uzun_tek_pencere_dk = > 1 sa tek pencere payı
  ozet.json            kapsam, toplamlar, "diğer" payı, kural sürümü
Süreler yerel saat (Europe/Istanbul) gün/saat sınırında bölünür. Aktif = class "" ve "__idle__" dışı satırlar.
Kategoriler kural tabanlı (KURALLAR, genel işaretler). "video-ders" (eğitim içerikli video) DAGITICI
değildir: odak sayılır, odak bloğunu bölmez. Kişiye özel ek kurallar repo dışında:
data/processed/worktrack/kategori.json = [{"kategori": "...", "class": "regex", "baslik": "regex"}, ...] (önce bakılır).
Tuna'nın öğrendiği/öğrenmek istediği konular (ders-main üretir, repo dışı): $CFV_OGRENME_JSON ya da
data/processed/worktrack/ogrenme.json — bu konular bir video başlığında geçiyorsa "video-ders" sayılır.
Önceki çıktı üzerine yazılmadan processed/worktrack/yedek/<tarih>/ altına alınır (günün ilk yedeği kalır).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

from cfv import db
from cfv.sources import worktrack as wt
from cfv.timeutil import DEFAULT_TZ

KURAL_SURUM = 3
# (kategori, class deseni, başlık deseni) — sırayla ilk eşleşen; desen None = her şey. Büyük/küçük harf duyarsız.
BROWSER = r"google-chrome|chromium|firefox|brave|vivaldi|microsoft-edge|zen|librewolf"
# Ders videosu dağıtıcı DEĞİLDİR (Tuna, 10 Ara 2026: "ders videosu izliyorum, ders çalışıyorum").
# Yalnız GENEL işaretler; kişiye özel başlık/kanal adı buraya yazılmaz (repo public) — onlar
# data/processed/worktrack/kategori.json'a. Ders kodu deseni büyük harf ister ((?-i:...)): "Top 100"
# gibi başlıklar ders sayılmasın.
VIDEO_SITE = r"youtube|vimeo|panopto|coursera|\bedx\b|udemy|khan academy|slide\.tunapro\.xyz"
# Üç öbek: (1) ders/kurs biçimi, (2) bilinen eğitim kaynakları, (3) akademik konu sözcükleri.
# Üçüncüsü gerekli: YouTube penceresinin başlığında KANAL ADI YOKTUR, yalnız video adı geçer —
# 10 Ara 2026'da "Essence of linear algebra" bu yüzden eğlence sanılıp uyarı çıkmıştı.
EGITIM = (r"(?-i:\b[A-Z]{2,4}[ _-]?\d{2,3}\b)|lecture|\bders\b|dersi\b|konu anlat|ünite|\bunite\b|"
          r"çözümlü|cozumlu|soru çöz|soru coz|recitation|problem session|öğretim|ogretim|\bcourse\b|"
          r"syllabus|ders notu|vize tekrar|final tekrar|\bchapter\b|\bbölüm \d|\blesson\b|\bproof\b|"
          r"theorem|teorem|ispat|introduction to|intro to|explained|\bexercise\b|alıştırma|alistirma|"
          r"khan academy|mit ocw|ocw\.mit|coursera|\bedx\b|udemy|nptel|üniversite|universite|academy|"
          r"3blue1brown|veritasium|numberphile|computerphile|organic chemistry tutor|professor leonard|"
          r"slide\.tunapro\.xyz|"
          r"linear algebra|lineer cebir|calculus|kalkülüs|kalkulus|türev|turev|integral|matris|matrix theory|matrix algebra|"
          r"diferansiyel|differential equation|olasılık|olasilik|probability|istatistik|statistics|"
          r"trigonometri|logaritma|geometri|\bgeometry\b|fourier|laplace|vektör|\bvectors?\b|"
          r"termodinamik|thermodynamic|statics|dynamics|mukavemet|akışkan|akiskan|fluid mechanic|"
          r"devre|\bcircuit|elektromanyetik|electromagnet|sinyal işleme|signal processing|transistor|mikroişlemci|"
          r"microprocessor|algoritma|algorithm|veri yapı|data structure|derleyici|compiler|"
          r"işletim sistemi|operating system|machine learning|makine öğrenme|neural network|sinir ağı|"
          r"fizik|\bphysics\b|kimya|\bchemistry\b|biyoloji|\bbiology\b|kuantum|quantum|"
          r"organik kimya|organic chemistry|moleküler|molecular")
KURALLAR: list[tuple[str, str | None, str | None]] = [
    ("toplanti", r"zoom|teams|webex|jitsi", None),
    ("toplanti", BROWSER, r"\bmeet\b|google meet|zoom|teams|webex|jitsi"),
    # video-ders "video"dan ÖNCE: eğitim işareti taşıyan oynatma odak sayılır, dağıtıcı değil.
    ("video-ders", r"mpv|vlc|celluloid|totem", EGITIM),
    ("video-ders", BROWSER, rf"(?=.*(?:{VIDEO_SITE}))(?=.*(?:{EGITIM}))"),
    ("video", r"mpv|vlc|celluloid|totem", None),
    ("video", BROWSER, r"youtube|netflix|twitch|disney\+|prime video|mubi|exxen|blutv|puhutv|vimeo|dizi|film izle"),
    ("sosyal", BROWSER, r"(^|\W)x$|/ x\b|twitter|instagram|facebook|reddit|tiktok|linkedin|bluesky|threads"),
    ("iletisim", r"thunderbird|telegram|discord|slack|signal|whatsapp|evolution", None),
    ("iletisim", BROWSER, r"whatsapp|gmail|outlook|telegram|discord|slack|inbox|gelen kutusu|\bmail\b"),
    ("ai", BROWSER, r"claude|chatgpt|gemini|perplexity|kimi|deepseek|mistral|copilot|ai studio"),
    ("gelistirme", r"code|codium|jetbrains|idea|pycharm|webstorm|neovim|gvim|zed|sublime", None),
    ("gelistirme", BROWSER, r"github|gitlab|gitea|localhost|127\.0\.0\.1|stack ?overflow|pypi|npm|docs?\b|"
                            r"documentation|api reference|readme|\.(py|js|ts|go|rs|md)\b"),
    ("agent", r"kitty|alacritty|foot|wezterm|konsole|gnome-terminal|xterm", r"^rush\b|claude|codex|\bbp\b"),
    ("terminal", r"kitty|alacritty|foot|wezterm|konsole|gnome-terminal|xterm", None),
    ("cad-3d", r"bambu|orca|prusa|cura|freerouting|kicad|freecad|openscad|blender|fusion|onshape", None),
    ("cad-3d", BROWSER, r"onshape|tinkercad|printables|thingiverse|makerworld"),
    ("oyun", r"minecraft|tlauncher|by-gdev|steam|lutris|heroic|prismlauncher|multimc", None),
    ("oyun", BROWSER, r"chess\.com|lichess|steam"),
    ("belge", r"evince|okular|zathura|libreoffice|soffice|xournal|obsidian", None),
    ("belge", BROWSER, r"\.pdf\b|google docs|google dokümanlar|sheets|e-tablolar|slides|notion|overleaf|"
                       r"powerpoint|microsoft word|excel"),
    ("planlama", BROWSER, r"notes|notlar|takvim|calendar|todo|tasks|görevler|google keep"),
    ("alisveris", BROWSER, r"trendyol|amazon|hepsiburada|\bn11\b|aliexpress|temu|ebay|satın al|sepet"),
    ("arama", BROWSER, r"google'da ara|google search|duckduckgo|\bbing\b"),
    ("web-bos", BROWSER, r"^(new tab|yeni sekme)$"),
    ("dosya-gorsel", r"thunar|dolphin|nautilus|nemo|pcmanfm|file-?roller|imv|feh|eog|gimp|inkscape|krita", None),
    ("kayit-uzak", r"obs|remote-viewer|virt-manager|vncviewer|remmina", None),
    ("sistem", r"nm-|blueman|pavucontrol|xdg-desktop-portal|share-picker|powerstats|librepods|settings|polkit|"
               r"waybar|rofi|wofi", None),
    ("web-diger", BROWSER, None),
]
DAGITICI = {"video", "sosyal", "oyun"}
# odak bloğu (tespit): ≥ 25 dk; aktif satırlar arası boşluk ≤ 2 dk; ardışık dikkat dağıtan > 2 dk bloğu böler;
# blok içindeki dikkat dağıtan payı < %10
ODAK_MIN, ODAK_GAP, DAGITICI_KES, DAGITICI_PAY = 25 * 60, 120.0, 120.0, 0.10
GECE_BITIS_SAAT = 6
DIGER_UYARI = 0.15
CIKTILAR = ("gunluk.tsv", "kategori_gunluk.tsv", "haftalik.tsv", "saat_gun.tsv", "odak_bloklari.tsv", "gece.tsv",
            "ozet.json")


def out_dir() -> Path:
    return db.data_dir() / "processed" / "worktrack"


# ---- kategori ----------------------------------------------------------------------------------------------

class Kategorici:
    def __init__(self, extra: list[dict] | None = None):
        rules = [(x["kategori"], x.get("class"), x.get("baslik")) for x in (extra or []) if x.get("kategori")]
        self.rules = [(k, re.compile(c, re.I) if c else None, re.compile(t, re.I) if t else None)
                      for k, c, t in rules + KURALLAR]
        self._cache: dict[tuple[str, str], str] = {}

    def __call__(self, cls: str | None, title: str | None) -> str:
        key = (cls or "", title or "")
        if key not in self._cache:
            self._cache[key] = self._match(*key)
        return self._cache[key]

    def _match(self, cls: str, title: str) -> str:
        # tarayıcı başlığının sonundaki " - Google Chrome" eki eşleşmeyi bozmasın
        t = re.sub(r"\s[-—–]\s(google chrome|chromium|mozilla firefox|firefox|brave|vivaldi)$", "", title, flags=re.I)
        for k, c, p in self.rules:
            if c is not None and not c.search(cls):
                continue
            if p is not None and not p.search(t):
                continue
            return k
        return "diger"


def load_extra(d: Path | None = None) -> list[dict]:
    p = (d or out_dir()) / "kategori.json"
    try:
        x = json.loads(p.read_text())
        ek = x if isinstance(x, list) else []
    except (OSError, ValueError):
        ek = []
    return ek + ogrenme_kurallari(d)


OGRENME_EN_COK = 400          # listeden alınacak en çok konu (regex şişmesin)
OGRENME_EN_KISA = 3           # 1-2 harfli konu her şeye uyar, alınmaz


def ogrenme_konulari(d: Path | None = None) -> list[str]:
    """Tuna'nın öğrendiği/öğrenmek istediği konular (ders-main üretir; REPO DIŞI, yalnız yerelde).

    Yol: $CFV_OGRENME_JSON ya da data/processed/worktrack/ogrenme.json (ders-main'in ürettiği
    /srv/ders/plan/ogreniyor.json'a sembolik bağ). Şema esnek: JSON'daki TÜM metinler konu sayılır,
    yalnız konu olmayan alanlar (updated, status, until, _about...) atlanır. Böylece ders-main'in
    courses[]{code,name,en[],tr[]} + fields[] + channels[] + generic[] düzeni de, düz liste de çalışır.
    Belgede üst seviye "konular" listesi varsa yalnız o (+ ders kodları) kullanılır: o liste elenmiştir.
    Dosya yoksa/bozuksa boş liste (kurallar aynen devam eder)."""
    p = Path(os.environ["CFV_OGRENME_JSON"]) if os.environ.get("CFV_OGRENME_JSON") \
        else (d or out_dir()) / "ogrenme.json"

    # Konu olmayan alanlar: tarih/durum/açıklama başlıkta geçerse yanlış eşleşir.
    atla = {"_about", "about", "updated", "status", "until", "from", "note", "aciklama", "açıklama", "url"}

    def dus(x, out):
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):
            for k, v in x.items():
                if str(k).lower() not in atla:
                    dus(v, out)
        elif isinstance(x, list):
            for v in x:
                dus(v, out)

    try:
        veri = json.loads(p.read_text())
    except (OSError, ValueError):
        return []
    ham: list[str] = []
    # Üstte elenmiş düz bir "konular" listesi varsa YALNIZ onu kullan: listeyi üreten (ders-main) kısa ve
    # çok anlamlı kelimeleri (matrix, final, limit, series) bile bile ayıklıyor; tüm belgeyi taramak onları
    # courses[].en üzerinden geri getirir ve "The Matrix" film başlığı ders sayılır. Ders kodları eklenir:
    # başlıkta geçtiğinde yanılma payı yok.
    if isinstance(veri, dict) and isinstance(veri.get("konular"), list) \
            and any(isinstance(x, str) for x in veri["konular"]):
        dus(veri["konular"], ham)
        for c in veri.get("courses") or []:
            if isinstance(c, dict) and isinstance(c.get("code"), str):
                ham.append(c["code"])
        # Belgenin geri kalanından YALNIZ çok kelimeli ifadeler ("static equilibrium", "autocad tutorial"):
        # tek kelimeler orada elenmemiştir, çok kelimeli olanın yanlış eşleşmesi pratikte yok. Böylece
        # liste sahibi uzun ifadeyi courses[].en'e yazdığında da yakalanır, konular'a kopyalaması gerekmez.
        gerisi: list[str] = []
        dus({k: v for k, v in veri.items() if k != "konular"}, gerisi)
        ham += [t for t in gerisi if len(t.split()) >= 2]
    else:
        try:
            dus(veri, ham)
        except RecursionError:
            return []
    gor, out = set(), []
    for t in ham:
        t = " ".join(t.split()).strip().lower()
        if len(t) >= OGRENME_EN_KISA and t not in gor:
            gor.add(t)
            out.append(t)
    return out[:OGRENME_EN_COK]


def ogrenme_kurallari(d: Path | None = None) -> list[dict]:
    """Öğrenme listesi → video-ders kuralları. Konu adı bir VIDEO sitesi başlığında geçiyorsa ders sayılır;
    kelime listesi yalnız bellekte, hiçbir çıktıya yazılmaz."""
    k = ogrenme_konulari(d)
    if not k:
        return []
    konu = "|".join(re.escape(t) for t in k)
    return [{"kategori": "video-ders", "class": BROWSER, "baslik": rf"(?=.*(?:{VIDEO_SITE}))(?=.*(?:{konu}))"},
            {"kategori": "video-ders", "class": r"mpv|vlc|celluloid|totem", "baslik": konu}]


# ---- zaman bölme -------------------------------------------------------------------------------------------

def _local(ts: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts, DEFAULT_TZ)


def hour_pieces(s: float, e: float):
    """[s, e) aralığını yerel saat sınırlarında böl: (yerel başlangıç datetime, saniye)."""
    t = s
    while t < e:
        lt = _local(t)
        nxt = (lt.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)).timestamp()
        u = min(e, nxt)
        yield lt, u - t
        t = u


def _hm(ts: float | None) -> str:
    return _local(ts).strftime("%H:%M") if ts is not None else ""


def _dk(sec: float) -> str:
    return f"{sec / 60:.1f}"


# ---- odak --------------------------------------------------------------------------------------------------

def focus_blocks(rows: list[dict], cat) -> list[dict]:
    """Tespit edilen odak blokları (kurallar modül başında). Kısa (≤ 2 dk) dikkat dağıtan ara blokta kalır ve payına
    sayılır; daha uzunu bloğu, başladığı anda bitirir. Blok dikkat dağıtanla başlamaz/bitmez. 1 saatten uzun tek
    pencere (girdi sayacı yok, açık kalmış olabilir) odak sayılmaz ve bloğu bitirir."""
    out: list[dict] = []
    cur: dict | None = None
    pend: list[tuple[float, float, str]] = []   # henüz bloğa katılmamış ardışık dikkat dağıtan satırlar
    last_end = None

    def close():
        nonlocal cur
        if cur and cur["end"] - cur["start"] >= ODAK_MIN and cur["dist"] / cur["active"] < DAGITICI_PAY:
            out.append(cur)
        cur = None

    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        k = cat(r.get("class"), r.get("title"))
        if last_end is not None and s - last_end > ODAK_GAP:
            close()
            pend = []
        last_end = e
        if e - s > wt.LONG_ROW:  # tek pencere > 1 sa: açık kalmış olabilir → odak sayılmaz, bloğu bitirir
            close()
            pend = []
            continue
        if k in DAGITICI:
            pend.append((s, e, k))
            if cur and sum(b - a for a, b, _ in pend) > DAGITICI_KES:
                close()
            continue
        if cur is None:
            cur = {"start": s, "end": e, "active": 0.0, "dist": 0.0, "cats": Counter()}
        else:
            for a, b, kk in pend:
                cur["dist"] += b - a
                cur["active"] += b - a
                cur["cats"][kk] += b - a
        pend = []
        cur["active"] += e - s
        cur["cats"][k] += e - s
        cur["end"] = e
    close()
    return out


def _overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


# ---- analiz ------------------------------------------------------------------------------------------------

def analyze(data: dict, cat: Kategorici) -> dict:
    """Tablolar (satır listeleri) + özet; yazmaz."""
    day_cat: dict[str, Counter] = defaultdict(Counter)
    day_info: dict[str, dict] = defaultdict(lambda: {"ilk": None, "son": None, "oturum": 0, "gecis": 0,
                                                    "odak_n": 0, "odak_sn": 0.0, "is_sn": 0.0, "gece_sn": 0.0,
                                                    "uzun_sn": 0.0})
    week_cat: dict[str, Counter] = defaultdict(Counter)
    wd_hour: Counter = Counter()
    nights: dict[str, dict] = defaultdict(lambda: {"sn": 0.0, "ilk": None, "son": None, "cats": Counter(),
                                                    "uzun": 0.0})
    focus_rows, totals = [], Counter()
    hosts = data["hostlar"]
    for host, hv in hosts.items():
        rows = hv["rows"]
        prev_cls = None
        for r in rows:
            if not wt.is_active(r):
                continue
            s, e = wt.row_span(r)
            k = cat(r.get("class"), r.get("title"))
            totals[k] += e - s
            d0 = _local(s).date().isoformat()
            info = day_info[d0]
            info["ilk"] = s if info["ilk"] is None else min(info["ilk"], s)
            if prev_cls is not None and r.get("class") != prev_cls:
                info["gecis"] += 1
            prev_cls = r.get("class")
            long_row = e - s > wt.LONG_ROW  # tek pencere > 1 sa: açık kalmış olabilir (girdi sayacı yok)
            for lt, sec in hour_pieces(s, e):
                d = lt.date().isoformat()
                day_cat[d][k] += sec
                iy, iw, _ = lt.isocalendar()
                week_cat[f"{iy}-W{iw:02d}"][k] += sec
                wd_hour[(lt.isoweekday(), lt.hour)] += sec
                di = day_info[d]
                di["son"] = max(di["son"] or 0, min(e, lt.timestamp() + sec))
                if r.get("work"):
                    di["is_sn"] += sec
                if long_row:
                    di["uzun_sn"] += sec  # güne düşen parçası (gece yarısını aşan satır bölünür)
                if lt.hour < GECE_BITIS_SAAT:
                    di["gece_sn"] += sec
                    n = nights[(lt.date() - dt.timedelta(days=1)).isoformat()]
                    n["sn"] += sec
                    n["ilk"] = lt.timestamp() if n["ilk"] is None else min(n["ilk"], lt.timestamp())
                    n["son"] = max(n["son"] or 0, lt.timestamp() + sec)
                    n["cats"][k] += sec
                    if long_row:
                        n["uzun"] += sec
        for grp in wt.sessions(rows):
            day_info[_local(wt.row_span(grp[0])[0]).date().isoformat()]["oturum"] += 1
        bl, _ = wt.block_summaries(hv["events"])
        wm = [(x["start"], x["end"] or x["start"] + (x["gecen_sn"] or 0), x) for x in bl
              if x["sonuc"] != "iptal" and (x["end"] or x["gecen_sn"])]
        for f in focus_blocks(rows, cat):
            ov = sum(_overlap(f["start"], f["end"], a, b) for a, b, _ in wm)
            d = _local(f["start"]).date().isoformat()
            day_info[d]["odak_n"] += 1
            day_info[d]["odak_sn"] += f["active"]
            focus_rows.append(["tespit", d, _hm(f["start"]), _hm(f["end"]), _dk(f["end"] - f["start"]),
                               _dk(f["active"]), f["cats"].most_common(1)[0][0],
                               f"{f['dist'] / f['active']:.3f}" if f["active"] else "0", _dk(ov), host])
        for a, b, x in wm:
            d = _local(a).date().isoformat()
            focus_rows.append(["workmode-" + x["sonuc"], d, _hm(a), _hm(b), _dk(b - a), "", "", "", "", host])
    focus_rows.sort(key=lambda r: (r[1], r[2], r[0]))

    days = sorted(day_cat)
    gunluk = []
    for d in days:
        i, c = day_info[d], day_cat[d]
        gunluk.append([d, _dk(sum(c.values())), _hm(i["ilk"]), _hm(i["son"]), i["oturum"], i["gecis"], i["odak_n"],
                       _dk(i["odak_sn"]), _dk(i["is_sn"]), _dk(i["gece_sn"]),
                       _dk(sum(v for k, v in c.items() if k in DAGITICI)), _dk(i["uzun_sn"]),
                       ",".join(f"{k}:{v / 60:.0f}" for k, v in c.most_common(3))])
    kat = [[d, k, _dk(v)] for d in days for k, v in sorted(day_cat[d].items(), key=lambda x: -x[1])]
    haft = []
    for w in sorted(week_cat):
        tot = sum(week_cat[w].values())
        haft += [[w, k, _dk(v), f"{v / tot:.3f}"] for k, v in sorted(week_cat[w].items(), key=lambda x: -x[1])]
    wd_days = Counter(dt.date.fromisoformat(d).isoweekday() for d in days)
    saat = [[wd, h, _dk(wd_hour[(wd, h)]), _dk(wd_hour[(wd, h)] / wd_days[wd]) if wd_days[wd] else "0"]
            for wd in range(1, 8) for h in range(24)]
    gece = [[n, _dk(v["sn"]), _hm(v["ilk"]), _hm(v["son"]),
             ",".join(f"{k}:{x / 60:.0f}" for k, x in v["cats"].most_common(3)), _dk(v["uzun"])]
            for n, v in sorted(nights.items())]
    total = sum(totals.values())
    ozet = {
        "kural_surum": KURAL_SURUM, "hostlar": sorted(hosts),
        "ilk_gun": days[0] if days else None, "son_gun": days[-1] if days else None, "veri_gunu": len(days),
        "aktif_sa": round(total / 3600, 1),
        "kategori_sa": {k: round(v / 3600, 1) for k, v in totals.most_common()},
        "diger_pay": round(totals.get("diger", 0) / total, 3) if total else 0.0,
        "web_diger_pay": round(totals.get("web-diger", 0) / total, 3) if total else 0.0,
        "odak_blogu": sum(1 for r in focus_rows if r[0] == "tespit"),
        "workmode_blogu": sum(1 for r in focus_rows if r[0].startswith("workmode")),
        "gece_sayisi": len(gece), "gece_sa": round(sum(v["sn"] for v in nights.values()) / 3600, 1),
        "uzun_tek_pencere_sa": round(sum(i["uzun_sn"] for i in day_info.values()) / 3600, 1),
        "ham": data["stats"],
    }
    bilinmeyen = ozet["diger_pay"] + ozet["web_diger_pay"]
    ozet["uyari"] = [f"sınıflanamayan pay (diğer + web-diğer) %{bilinmeyen * 100:.0f} > %{DIGER_UYARI * 100:.0f}: "
                     "kurallar genişletilmeli"] if bilinmeyen > DIGER_UYARI else []
    return {
        "gunluk.tsv": (["gun", "aktif_dk", "ilk", "son", "oturum", "gecis", "odak_blok", "odak_dk", "workmode_dk",
                        "gece_dk", "dagitici_dk", "uzun_tek_pencere_dk", "en_cok"], gunluk),
        "kategori_gunluk.tsv": (["gun", "kategori", "dk"], kat),
        "haftalik.tsv": (["hafta", "kategori", "dk", "pay"], haft),
        "saat_gun.tsv": (["haftagunu", "saat", "toplam_dk", "ort_dk"], saat),
        "odak_bloklari.tsv": (["tur", "gun", "basla", "bitis", "sure_dk", "aktif_dk", "baskin", "dagitici_pay",
                               "workmode_ortusme_dk", "host"], focus_rows),
        "gece.tsv": (["gece", "dk", "ilk", "son", "en_cok", "uzun_tek_pencere_dk"], gece),
        "ozet.json": ozet,
    }


def _tsv(header, rows) -> str:
    def cell(v):
        return str(v).replace("\t", " ").replace("\n", " ")
    return "\n".join("\t".join(cell(v) for v in r) for r in [header, *rows]) + "\n"


def write(res: dict, d: Path | None = None, *, today: dt.date | None = None) -> dict:
    d = d or out_dir()
    today = today or dt.date.today()
    d.mkdir(parents=True, exist_ok=True)
    yd = d / "yedek" / today.isoformat()
    backed = []
    for name in CIKTILAR:
        p = d / name
        if p.exists() and not (yd / name).exists():
            yd.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, yd / name)
            backed.append(name)
    for name in CIKTILAR:
        v = res[name]
        text = json.dumps(v, ensure_ascii=False, indent=1) + "\n" if name.endswith(".json") else _tsv(*v)
        tmp = d / f".{name}.yeni"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, d / name)
    return {"klasor": str(d), "yedeklenen": backed}


def run(*, dry_run: bool = False) -> dict:
    data = wt.load()
    res = analyze(data, Kategorici(load_extra()))
    out = {"ozet": res["ozet.json"], "satir": {k: len(v[1]) for k, v in res.items() if k.endswith(".tsv")}}
    if not dry_run:
        out["yazim"] = write(res)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="hesapla, yazma (yalnız sayılar)")
    args = ap.parse_args(argv)
    try:
        out = run(dry_run=args.dry_run)
    except FileNotFoundError as e:  # ilk çekimden önce: sorun değil (yokluğu akis.tazelik izler)
        print(json.dumps({"atlandi": f"ham veri yok: {e}"}, ensure_ascii=False))
        return 0
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
