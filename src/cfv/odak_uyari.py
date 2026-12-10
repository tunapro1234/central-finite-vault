"""Odak uyarısı: Tuna ŞU AN dağılmışsa kısa, doğrudan bir bildirim (laptop-notify) + cfv-main'e kopya.

    python -m cfv.odak_uyari [--dry-run] [--simdi 2026-12-03T15:00]      (cfv-odak-uyari.timer, 2 dk'da bir)

İlke (2026-12-04): uyarı yalnız davranış SÜRERKEN gelir; geçmişi cezalandırmaz. Eski kural (son 45 dk'nın payı)
Tuna videoyu bırakıp işe döndükten sonra uyarıyordu; artık ölçülen şey kesintisiz serinin kendisi ve son dakikalar.

Kaynak: /srv/worktrack/data/<host>/activity.jsonl (laptop rsync ile 15 dk'da bir ve blok bitiminde iter; SALT-OKUR).
Bir satır pencere odağı DEĞİŞİNCE yazılır: o an açık olan pencere dosyada yoktur. Laptop current.json'u da
itiyorsa (30 sn'de bir tazelenen açık pencere) o da okunur ve açık pencere bilinir. "Son bilinen an" (t1) verinin
son anıdır; şimdiden en çok BILINMEYEN önceyse değerlendirilir, değilse "bilinmiyor" (eski bilgiyle uyarı yok).
Canlı ek sinyal: sunucudaki tmux istemcilerinin (rush) son klavye/fare girdisi; son bilinen andan ya da son DONUS'tan
beri girdi varsa Tuna agent terminalindedir → dağılma uyarısı yok.
Kategoriler cfv.worktrack_analiz (KURALLAR + özel kategori.json); 1 sa'ten uzun tek pencere sayılmaz.
Ders videosu (kategori "video-ders") dağıtıcı değil İŞ sayılır: eğitim işareti taşıyan YouTube/oynatıcı
penceresi seriyi bozar, uyarı gelmez. Başlık yalnız platform adıysa içerik bilinmiyordur → eşik
SERI_ESIK_BELIRSIZ'e uzar (hemen uyarma). Başlık metni belleğin dışına hiç çıkmaz.

Kurallar (açıklanabilir; t1 = son bilinen an):
  (a) dagilma  dağıtıcı (video/sosyal/oyun) serisi ≥ SERI_ESIK. Seri başı: t1'den geriye, ≥ KIRIK_IS iş
               (geliştirme/agent/terminal/belge/ai/planlama/cad) ya da ≥ KIRIK_BOS dağıtıcısız süre görülen ilk
               noktaya kadar; aradaki kısa iş/boşluklar seriyi bozmaz. Seride dağıtıcı payı ≥ SERI_PAY, son
               SON_DAG içinde dağıtıcı payı ≥ %50, son DONUS içinde iş < DONUS_IS ve tmux girdisi yok.
  (b) zapping  son OLCUM'da saatte > GECIS_ESIK uygulama geçişi, odak bloğu yok VE son SON içinde de öyle.
  (c) agent    son OLCUM'da ≥ KOK_ESIK farklı kök hiyerarşide agent konuşması (her kök ≥ 30 sn) VE son SON
               içinde hâlâ ≥ 2 kök.
Tekrar: aynı dağılma serisi sürerse seri ≥ 30 dk ve ilkinden ≥ 15 dk sonra bir kez daha (sert metin), sonra en
çok saatte 1. Farklı seri ya
da neden: önceki uyarıdan en az YENI_ARALIK sonra; zapping/agent kendi içinde saatte 1. Günde en çok 5.

Sessizlik: 23:30–06:30; veri 25 dk'dır gelmiyorsa; son pencere toplantı uygulamasıysa; o an takvimde (birincil,
gog-ro salt-okur) insanlı etkinlik (toplantı/Çerçi/görüşme… ya da katılımcılı/Meet) ya da planlı boş zaman
(mola/yemek/uyku/spor…; tüm gün tatil/izin) varsa; dağılma uyarısı ayrıca takvimde saatli ders/çalışma
bloğu varsa gitmez. Takvim okunamazsa uyarı gider (günlüğe yazılır).
Metin: kategori + şu anki seri süresi; varyantlar döngüyle seçilir. Durum: data/processed/worktrack/odak-uyari.json.
Ham pencere başlığı / video adı hiçbir çıktıya yazılmaz. cfv.sqlite'a hiç dokunulmaz.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from cfv import db
from cfv import worktrack_analiz as wa
from cfv.sources import worktrack as wt
from cfv.timeutil import DEFAULT_TZ

SRC = Path(os.environ.get("CFV_WORKTRACK_SRC", "/srv/worktrack/data")) / os.environ.get("CFV_ODAK_HOST", "tunarch")
TAIL_BYTES = 4 * 2**20          # canlı dosyanın sonu (~ son günler); tamamı okunmaz
GERI = 3 * 3600                 # seri en çok bu kadar geriye aranır
# (a) dağılma serisi
SERI_ESIK = 12 * 60
SERI_PAY = 0.6
KIRIK_IS = 3 * 60               # seriyi bitiren iş süresi (dağıtıcısız aralıkta toplam)
KIRIK_BOS = 8 * 60              # ... ya da dağıtıcısız (nötr/boşta/veri yok) aralık
SON_DAG = 3 * 60                # "hâlâ" penceresi
DONUS = 4 * 60                  # işe dönüş: son 4 dk'da ≥ 2 dk iş ya da tmux girdisi
DONUS_IS = 2 * 60
IS = {"gelistirme", "agent", "terminal", "cad-3d", "belge", "ai", "planlama", "video-ders"}
# Başlık okunamıyorsa (yalnız platform adı ya da boş) video ders mi eğlence mi bilinmez: hemen uyarma,
# eşiği uzat (Tuna, 10 Ara 2026). Başlık metni yalnız burada, bellekte kullanılır; hiçbir çıktıya yazılmaz.
SERI_ESIK_BELIRSIZ = 25 * 60
BELIRSIZ_PAY = 0.5
_PLATFORM_RE = re.compile(r"^(?:youtube|youtube music|netflix|twitch|vimeo|disney\+?|prime video|mubi|exxen|"
                          r"blutv|puhutv|mpv|vlc|video|watch|izle|oynat)?$", re.I)
_KUYRUK_RE = re.compile(r"\s[-—–]\s(?:youtube|youtube music|netflix|twitch|vimeo|google chrome|chromium|"
                        r"mozilla firefox|firefox|brave|vivaldi)$", re.I)
# (b), (c)
OLCUM = 15 * 60
SON = 5 * 60
MIN_AKTIF = 8 * 60              # OLCUM içinde en az bu kadar aktif süre
SON_MIN_AKTIF = 2 * 60
GECIS_ESIK = 150.0              # saatte geçiş; 60 = pencerelerin medyanı (65/sa), tahmin gücü yok → p95
KOK_ESIK = 6
KOK_MIN_SN = 30
SON_KOK_MIN_SN = 10
# zaman / sınırlar
BILINMEYEN = 10 * 60            # son bilinen an bundan eskiyse değerlendirme yok
VERI_ESKI = 25 * 60             # dosya bu kadar süredir sunucuya gelmediyse (ctime) yok
TEKRAR = 15 * 60                # aynı seride ikinci (sert) uyarı: ilkinden ≥ 15 dk sonra VE seri ≥ SERT_ESIK
SERT_ESIK = 30 * 60
ARALIK = 60 * 60
YENI_ARALIK = 20 * 60
GUNLUK_EN_COK = 5
SESSIZ = (dt.time(23, 30), dt.time(6, 30))
UST = {"server-main", "blueprint"}
AGENT_RE = re.compile(r"^(rush|lush|wush)\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s*$")
INSAN_RE = re.compile(r"çerçi|cerci|toplant[ıi]|meeting|görüşme|gorusme|\bcall\b|zoom|\bmeet\b|sunum|mülakat|"
                      r"mulakat|birebir|1:1|randevu", re.I)
MOLA_RE = re.compile(r"mola|yeme[kğ]|öğle|ogle|kahvalt|lunch|dinner|\bbreak\b|dinlen|boş zaman|bos zaman|serbest|"
                     r"şekerleme|sekerleme|\bnap\b|uyku|spor|yürüyüş|yuruyus|antrenman|\bgym\b|tatil|izin", re.I)
TATIL_RE = re.compile(r"tatil|izin|bayram|\boff\b", re.I)
# Takvimde ders/çalışma bloğu varsa video dağılma sayılmaz: başlık sözlüğü eksik kalsa bile
# "ders çalışıyorum" bilgisi takvimden gelir (Tuna, 10 Ara 2026).
DERS_RE = re.compile(r"(?-i:\b[A-Z]{2,4}[ _-]?\d{3}\b)|\bders\b|dersi\b|lecture|\bcourse\b|ödev|odev|"
                     r"çalışma|calisma|\bstudy\b|sınav|sinav|vize|final|quiz|lab\b|tekrar", re.I)
GOG = os.environ.get("CFV_GOG", str(db.REPO_ROOT / "src" / "gsync" / "gog-ro"))
BP_TTL = 3600

METIN = {
    "dagilma": [
        "Tuna, iş var, napıyon? {dk} dk'dır {kat}.",
        "Napıyon Tuna? {dk} dk'dır {kat}. Hadi işe.",
        "Tuna, {dk} dk'dır {kat} açık. İşe dön.",
        "{dk} dk oldu, hâlâ {kat}. Kapat, işe dön Tuna.",
        "Tuna, {kat} {dk} dk'dır sürüyor. İş seni bekliyor.",
    ],
    "dagilma_sert": [
        "Tuna, {dk} dk oldu, hâlâ {kat}. Yeter, kapat şunu, şimdi işe dön.",
        "Hâlâ {kat}, {dk} dk'dır. Kapat Tuna, iş bekliyor. Şimdi.",
        "Tuna, ikinci kez söylüyorum: {dk} dk'dır {kat}. Kapat ve işe dön.",
        "{dk} dk {kat}. Bu kadar yeter Tuna, kapat ve kalk.",
        "Tuna, ciddiyim: {dk} dk'dır {kat}. Sekmeyi kapat, şimdi.",
    ],
    "zapping": [
        "Tuna, {dk} dk'dır pencereden pencereye atlıyorsun. Birini seç, ona dön.",
        "Napıyon Tuna? {dk} dk'dır sekme sekme geziyorsun. Tek işe dön.",
        "Tuna, {dk} dk'dır hiçbir pencerede durmuyorsun. Bir tane seç.",
        "{dk} dk'dır zıplıyorsun Tuna. Tek pencere, tek iş.",
        "Tuna, dağıldın: {dk} dk'dır pencere değiştirip duruyorsun. Birine otur.",
    ],
    "agent": [
        "Tuna, {dk} dk'da {kok} ayrı agent ağacı arasında gidip geldin. Birini seç.",
        "Napıyon Tuna? {kok} agent ağacı arasında koşturuyorsun. Birine dön.",
        "Tuna, {kok} ağaç birden açık. Birini bitir, sonra öbürüne geç.",
        "{kok} ayrı agent ağacı, {dk} dk. Tuna, birine odaklan.",
        "Tuna, {kok} kök arasında bölünüyorsun. En önemlisini seç, ona dön.",
    ],
}
KAT_AD = {"video": "video", "sosyal": "sosyal medya", "oyun": "oyun"}


def state_path() -> Path:
    return db.data_dir() / "processed" / "worktrack" / "odak-uyari.json"


# ---- veri ---------------------------------------------------------------------------------------------------

def read_tail(p: Path, nbytes: int = TAIL_BYTES) -> list[dict]:
    """Canlı dosyanın sonu → satırlar (start sırasında). İlk (yarım) satır ve okunamayanlar atılır."""
    with open(p, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - nbytes))
        data = f.read()
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]
    if data and not data.endswith(b"\n"):
        lines = lines[:-1]   # yazılırken kopyalanmış son satır
    rows = []
    for ln in lines:
        r = wt.parse_line(ln.decode("utf-8", "replace"))
        if r and "start" in r:
            rows.append(r)
    rows.sort(key=lambda r: wt._f(r.get("start")))
    return rows


def acik_pencere(rows: list[dict], p: Path) -> list[dict]:
    """Laptop current.json'u da itiyorsa açık pencereyi (start → seen) satır olarak ekle. Yoksa rows aynen."""
    try:
        cur = json.loads(p.read_text())
        s, seen = float(cur["start"]), float(cur["seen"])
    except (OSError, ValueError, KeyError, TypeError):
        return rows
    last = max((wt.row_span(r)[1] for r in rows), default=0.0)
    if seen <= s or seen <= last or s < last - 1:
        return rows      # eski ya da dosyadaki satırlarla çakışıyor
    return [*rows, {"start": s, "end": seen, "dur": seen - s, "class": cur.get("class", ""),
                    "title": cur.get("title", ""), "acik": True}]


def gelis_ani(p: Path) -> float:
    """Dosyanın sunucuya son geliş anı. rsync -a laptop'taki mtime'ı korur (= son odak değişimi); geliş ctime'dır."""
    return p.stat().st_ctime


def pencere(rows: list[dict], t0: float, t1: float) -> list[tuple[float, float, dict]]:
    """[t0, t1)'e kırpılmış aktif satırlar; 1 sa'ten uzun tek pencere hariç."""
    out = []
    for r in rows:
        if not wt.is_active(r):
            continue
        s, e = wt.row_span(r)
        if e <= t0 or s >= t1 or e - s > wt.LONG_ROW:
            continue
        out.append((max(s, t0), min(e, t1), r))
    return out


def tmux_son_girdi() -> float | None:
    """Sunucudaki tmux istemcilerinin (rush) son girdi anı. Canlı; okunamazsa None."""
    try:
        p = subprocess.run(["tmux", "list-clients", "-F", "#{client_activity}"], capture_output=True, text=True,
                           timeout=10)
        ts = [float(x) for x in p.stdout.split() if x.strip().isdigit()]
        return max(ts) if ts else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


# ---- hiyerarşi (bp ağacı) ----------------------------------------------------------------------------------

class Hiyerarsi:
    """Agent adı → kök hiyerarşi (server-main'in hemen altındaki ata). Üst seviye (server-main, blueprint) 'UST'."""

    def __init__(self, parents: dict[str, str | None]):
        self.par = parents
        self.names = sorted(parents)

    @classmethod
    def from_bp(cls, cache: Path | None = None) -> Hiyerarsi:
        cache = cache or db.data_dir() / "processed" / "worktrack" / ".bp-agaci.json"
        try:
            if time.time() - cache.stat().st_mtime < BP_TTL:
                return cls(json.loads(cache.read_text()))
        except (OSError, ValueError):
            pass
        par: dict[str, str | None] = {}
        try:
            st = json.loads(subprocess.run(["bp", "status", "--json"], capture_output=True, text=True,
                                           timeout=60).stdout)
            par = {a["name"]: a.get("parent") for a in st["agents"]}
            ar = json.loads(subprocess.run(["bp", "archive", "--list", "--json"], capture_output=True, text=True,
                                           timeout=60).stdout)
            for x in ar:
                a = x.get("agent", x)
                par.setdefault(a["name"], a.get("parent"))
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(par))
            os.replace(tmp, cache)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            try:
                par = json.loads(cache.read_text())
            except (OSError, ValueError):
                par = {}
        return cls(par)

    def _root(self, n: str) -> str:
        seen = set()
        while self.par.get(n) and self.par[n] != "server-main" and n not in seen:
            seen.add(n)
            n = self.par[n]
        return n

    def _resolve(self, n: str) -> str | None:
        if n in self.par:
            return n
        kids = [k for k in self.names if k.startswith(n + "-")]
        if kids:
            return Counter(self._root(k) for k in kids).most_common(1)[0][0]
        m = difflib.get_close_matches(n, self.names, n=1, cutoff=0.85)
        return m[0] if m else None

    def kok(self, cmd: str, n: str) -> str:
        if cmd != "rush":   # lush = laptop, wush = ayrı makine: bp ağacında yok → ön ek kök
            return "UST" if n == "main" else f"{cmd}:{re.sub(r'[0-9]+$', '', n.split('-')[0])}"
        r = self._resolve(n)
        if r is None:
            return n.split("-")[0]
        k = self._root(r)
        return "UST" if (r in UST or r.startswith("server-main") or k in UST or k.startswith("server-main")) else k


# ---- ölçüm --------------------------------------------------------------------------------------------------

def seri(w: list[tuple[float, float, str]], t1: float) -> dict | None:
    """Kategorili aktif parçalar [(s, e, kat)] → t1'de biten dağıtıcı serisi ya da None.

    Geriye doğru yürür; dağıtıcısız bir aralıkta (sonraki dağıtıcının başından geriye) toplam iş ≥ KIRIK_IS ya da
    aralığın kendisi (boşluk dahil) ≥ KIRIK_BOS olunca durur. Seri başı = görülen en eski dağıtıcı parçanın başı."""
    bas, dag, kat = None, 0.0, Counter()
    ara_son, is_sn = t1, 0.0          # süren dağıtıcısız aralığın sonu (= sonraki dağıtıcının başı) ve içindeki iş
    for s, e, k in reversed(w):
        if k in wa.DAGITICI:
            if ara_son - e >= KIRIK_BOS:
                break
            bas, dag, ara_son, is_sn = s, dag + e - s, s, 0.0
            kat[k] += e - s
        else:
            if k in IS:
                is_sn += e - s
            if is_sn >= KIRIK_IS or ara_son - s >= KIRIK_BOS:
                break
    if bas is None:
        return None
    return {"bas": bas, "sn": t1 - bas, "pay": dag / (t1 - bas) if t1 > bas else 0.0, "kat": kat.most_common(1)[0][0]}


def baslik_belirsiz(title: str | None) -> bool:
    """Başlık içerik hakkında hiçbir şey söylemiyor mu? (boş ya da yalnız platform adı)"""
    t = (title or "").strip()
    for _ in range(3):                       # "Ad - YouTube - Google Chrome" gibi zincirli ekler
        t2 = _KUYRUK_RE.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    return bool(_PLATFORM_RE.match(t))


def _gecis(w) -> int:
    return sum(1 for (_, _, a), (_, _, b) in zip(w, w[1:]) if a.get("class") != b.get("class"))


def _hiz(rows, t0, t1) -> tuple[float, float]:
    """[t0, t1) için (aktif sn, saatte geçiş)."""
    w = pencere(rows, t0, t1)
    akt = sum(e - s for s, e, _ in w)
    return akt, (_gecis(w) / (akt / 3600) if akt else 0.0)


def _koklar(rows, t0, t1, cat, hy, min_sn) -> list[str]:
    kok = Counter()
    for s, e, r in pencere(rows, t0, t1):
        m = AGENT_RE.match((r.get("title") or "").strip())
        if m and cat(r.get("class"), r.get("title")) in ("agent", "terminal"):
            kok[hy.kok(m.group(1), m.group(2))] += e - s
    return sorted(k for k, v in kok.items() if k != "UST" and v >= min_sn)


def olc(rows: list[dict], t1: float, cat, hy: Hiyerarsi | None) -> dict:
    """t1'de (son bilinen an) biten ölçüler. Yalnız kategori ve sayılar; başlık içermez."""
    pw = pencere(rows, t1 - GERI, t1)
    w = [(s, e, cat(r.get("class"), r.get("title"))) for s, e, r in pw]
    sr = seri(w, t1)
    # Seri içinde başlığı okunamayan dağıtıcı sürenin payı (yalnız sayı dışarı çıkar, başlık değil).
    belirsiz = 0.0
    if sr and sr["sn"] > 0:
        for (s, e, r), (_, _, k) in zip(pw, w):
            if k in wa.DAGITICI and e > sr["bas"] and baslik_belirsiz(r.get("title")):
                belirsiz += min(e, t1) - max(s, sr["bas"])
        belirsiz /= sr["sn"]
    son_dag = sum(min(e, t1) - max(s, t1 - SON_DAG) for s, e, k in w if k in wa.DAGITICI and e > t1 - SON_DAG)
    son_is = sum(min(e, t1) - max(s, t1 - DONUS) for s, e, k in w if k in IS and e > t1 - DONUS)
    akt, hiz = _hiz(rows, t1 - OLCUM, t1)
    son_akt, son_hiz = _hiz(rows, t1 - SON, t1)
    zap = 0
    for i in range(12):            # geriye 5 dk'lık dilimler: hâlâ zapping olan ardışık dilim sayısı
        a, h = _hiz(rows, t1 - (i + 1) * SON, t1 - i * SON)
        if a < SON_MIN_AKTIF or h <= GECIS_ESIK:
            break
        zap += 1
    # odak bloğu: pencereyle kesişen satırlar üzerinde (blok pencerenin başından önce başlamış olabilir)
    full = [r for r in rows if wt.row_span(r)[1] > t1 - OLCUM - 3600 and wt.row_span(r)[0] < t1]
    odak = [f for f in wa.focus_blocks(full, cat) if f["end"] > t1 - OLCUM and f["start"] < t1]
    kok = son_kok = 0
    if hy is not None:
        kok = len(_koklar(rows, t1 - OLCUM, t1, cat, hy, KOK_MIN_SN))
        son_kok = len(_koklar(rows, t1 - SON, t1, cat, hy, SON_KOK_MIN_SN))
    return {"seri_dk": round(sr["sn"] / 60, 1) if sr else 0.0, "seri_bas": round(sr["bas"]) if sr else None,
            "seri_pay": round(sr["pay"], 2) if sr else 0.0, "seri_kat": sr["kat"] if sr else None,
            "son_dag": round(son_dag / SON_DAG, 2), "son_is_dk": round(son_is / 60, 1),
            "aktif_dk": round(akt / 60, 1), "gecis_saat": round(hiz, 1), "son_aktif_dk": round(son_akt / 60, 1),
            "son_gecis_saat": round(son_hiz, 1), "zap_dk": zap * SON // 60, "odak_blogu": bool(odak),
            "belirsiz_pay": round(belirsiz, 2),
            "kok": kok, "son_kok": son_kok}


def nedenler(m: dict) -> list[str]:
    out = []
    esik = SERI_ESIK_BELIRSIZ if m.get("belirsiz_pay", 0.0) >= BELIRSIZ_PAY else SERI_ESIK
    if (m["seri_dk"] * 60 >= esik and m["seri_pay"] >= SERI_PAY and m["son_dag"] >= 0.5
            and m["son_is_dk"] * 60 < DONUS_IS):
        out.append("dagilma")
    if (m["aktif_dk"] * 60 >= MIN_AKTIF and m["gecis_saat"] > GECIS_ESIK and not m["odak_blogu"]
            and m["son_aktif_dk"] * 60 >= SON_MIN_AKTIF and m["son_gecis_saat"] > GECIS_ESIK):
        out.append("zapping")
    if m["kok"] >= KOK_ESIK and m["son_kok"] >= 2:
        out.append("agent")
    return out


# ---- sınırlar -----------------------------------------------------------------------------------------------

def sessiz_saat(now: dt.datetime) -> bool:
    t = now.astimezone(DEFAULT_TZ).time()
    return t >= SESSIZ[0] or t < SESSIZ[1]


def sinir(state: dict, now: dt.datetime, neden: str = "dagilma", seri_bas: float | None = None,
          seri_sn: float = 0.0) -> tuple[str | None, int]:
    """Döner: (engel sebebi ya da None, seviye). Seviye 2 = aynı dağılma serisinde tekrar (sert metin)."""
    sent = [(dt.datetime.fromisoformat(x["zaman"]), x) for x in state.get("gonderilen", [])]
    today = now.astimezone(DEFAULT_TZ).date()
    if sum(1 for t, _ in sent if t.astimezone(DEFAULT_TZ).date() == today) >= GUNLUK_EN_COK:
        return "gunde-5", 1
    if not sent:
        return None, 1
    if neden == "dagilma" and seri_bas is not None:
        ayni = [t for t, x in sent if x.get("neden") == "dagilma" and x.get("seri_bas") is not None
                and seri_bas - 60 <= x["seri_bas"] <= now.timestamp()]
        if ayni:
            gecen = (now - max(ayni)).total_seconds()
            erken = gecen < TEKRAR or seri_sn < SERT_ESIK if len(ayni) == 1 else gecen < ARALIK
            return ("tekrar-bekle" if erken else None), 2
    if (now - max(t for t, _ in sent)).total_seconds() < YENI_ARALIK:
        return "yeni-aralik", 1
    if neden != "dagilma" and any(x.get("neden") == neden and (now - t).total_seconds() < ARALIK for t, x in sent):
        return "saatte-1", 1
    return None, 1


def _simdiki(events: list[dict], now: dt.datetime):
    """O an süren etkinlikler: (etkinlik, saatli mi)."""
    for e in events:
        if e.get("status") == "cancelled":
            continue
        try:
            s = dt.datetime.fromisoformat(e["start"]["dateTime"])
            en = dt.datetime.fromisoformat(e["end"]["dateTime"])
            saatli = True
        except (KeyError, TypeError, ValueError):
            try:
                s = dt.datetime.combine(dt.date.fromisoformat(e["start"]["date"]), dt.time(), DEFAULT_TZ)
                en = dt.datetime.combine(dt.date.fromisoformat(e["end"]["date"]), dt.time(), DEFAULT_TZ)
                saatli = False
            except (KeyError, TypeError, ValueError):
                continue
        if s <= now < en:
            yield e, saatli


def _txt(e: dict) -> str:
    return f"{e.get('summary') or ''} {(e.get('description') or '')[:300]}"


def insan_etkinligi(events: list[dict], now: dt.datetime) -> bool:
    """O an süren (saatli) etkinlik insanla mı: anahtar sözcük ya da başka katılımcı/Meet bağlantısı."""
    for e, saatli in _simdiki(events, now):
        if not saatli:
            continue   # tüm gün etkinliği insanla görüşme sayılmaz
        if INSAN_RE.search(_txt(e)) or e.get("hangoutLink") or e.get("conferenceData"):
            return True
        if sum(1 for a in e.get("attendees") or [] if not a.get("self")) >= 1:
            return True
    return False


def planli_bosluk(events: list[dict], now: dt.datetime) -> bool:
    """O an takvimde planlı boş zaman mı: saatli mola/yemek/uyku/spor… ya da tüm gün tatil/izin."""
    return any((MOLA_RE if saatli else TATIL_RE).search(_txt(e)) for e, saatli in _simdiki(events, now))


def ders_etkinligi(events: list[dict], now: dt.datetime) -> bool:
    """O an takvimde saatli bir ders/çalışma bloğu var mı (tüm gün etkinlikleri sayılmaz)."""
    return any(saatli and DERS_RE.search(_txt(e)) for e, saatli in _simdiki(events, now))


def takvim(now: dt.datetime) -> list[dict]:
    """Birincil takvimde now'ı kapsayan etkinlikler (gog-ro: yalnız calendar events geçer)."""
    from cfv.gcal_sync import account
    f = (now - dt.timedelta(hours=12)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t = (now + dt.timedelta(minutes=1)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = subprocess.run([GOG, "--enable-commands=calendar", "--no-input", "--color=never", "--account", account(),
                        "calendar", "events", "primary", "--from", f, "--to", t, "--json"],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"gog rc={p.returncode}: {p.stderr.strip()[:200]}")
    d = json.loads(p.stdout)
    return d.get("events", []) if isinstance(d, dict) else d


# ---- metin --------------------------------------------------------------------------------------------------

def metin(tur: str, m: dict, state: dict) -> tuple[str, int]:
    """Varyant: bu türde son kullanılandan sonraki (döngü) — aynı cümle art arda gelmez.

    Yalnız kategori ve süre/sayı yazılır; pencere başlığı hiçbir zaman."""
    used = [x["varyant"] for x in state.get("gonderilen", []) if x.get("tur", x.get("neden")) == tur]
    i = (used[-1] + 1) % len(METIN[tur]) if used else 0
    kat = KAT_AD.get(m.get("seri_kat") or "", "video")
    dk = {"dagilma": m.get("seri_dk"), "dagilma_sert": m.get("seri_dk"), "zapping": m.get("zap_dk"),
          "agent": OLCUM / 60}[tur]
    return METIN[tur][i].format(dk=round(dk or 0), kat=kat, kok=m.get("kok", 0)), i


# ---- durum --------------------------------------------------------------------------------------------------

def load_state(p: Path | None = None) -> dict:
    try:
        return json.loads((p or state_path()).read_text())
    except (OSError, ValueError):
        return {"gonderilen": []}


def save_state(state: dict, p: Path | None = None) -> None:
    p = p or state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat()
    state["gonderilen"] = [x for x in state.get("gonderilen", []) if x["zaman"] >= cut][-200:]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


# ---- karar --------------------------------------------------------------------------------------------------

def karar(rows: list[dict], now: dt.datetime, state: dict, cat, hy, *, geldi: float | None = None,
          girdi: float | None = None, takvim_fn=takvim) -> dict:
    """Tek tur: {'karar': 'gonder'|'yok', 'sebep': ..., 'olcum': ..., 'metin': ...}. Yan etki yok.

    geldi: kaynağın sunucuya son geliş anı (ctime); girdi: tmux istemcilerinin son girdi anı (canlı)."""
    out: dict = {"zaman": now.isoformat(timespec="seconds")}
    if sessiz_saat(now):
        return {**out, "karar": "yok", "sebep": "sessiz-saat"}
    ts = now.timestamp()
    if geldi is not None and ts - geldi > VERI_ESKI:
        return {**out, "karar": "yok", "sebep": "veri-eski"}
    gecmis = [r for r in rows if wt.row_span(r)[0] <= ts]
    akt = [r for r in gecmis if wt.is_active(r)]
    if not akt:
        return {**out, "karar": "yok", "sebep": "bilinmiyor"}
    t1 = min(ts, max(wt.row_span(r)[1] for r in gecmis))
    son = max(akt, key=lambda r: wt.row_span(r)[1])
    out["bilinmeyen_dk"] = round((ts - t1) / 60, 1)
    if ts - wt.row_span(son)[1] > BILINMEYEN:     # boşta ya da laptop son dakikaları henüz itmedi
        return {**out, "karar": "yok", "sebep": "bilinmiyor"}
    if cat(son.get("class"), son.get("title")) == "toplanti":   # görüntülü görüşme penceresi açık
        return {**out, "karar": "yok", "sebep": "toplantida"}
    m = olc(gecmis, t1, cat, hy)
    out["olcum"] = m
    ns = nedenler(m)
    # tmux girdisi son bilinen andan (t1: dosyadaki son satırın bitişi = bir odak değişimi) ya da son DONUS'tan
    # beri varsa Tuna o değişimle agent terminaline geçmiştir: dosya bunu ancak 15 dk sonra gösterir.
    if "dagilma" in ns and girdi is not None and girdi >= min(t1, ts - DONUS):
        ns.remove("dagilma")
        out["tmux_girdi"] = True                 # şu an agent terminalinde yazıyor: işe dönmüş
    if not ns:
        return {**out, "karar": "yok", "sebep": "tmux-girdi" if out.get("tmux_girdi") else "normal"}
    out["nedenler"] = ns
    neden = ns[0]
    lim, seviye = sinir(state, now, neden, m["seri_bas"] if neden == "dagilma" else None, m["seri_dk"] * 60)
    if lim:
        return {**out, "karar": "yok", "sebep": lim}
    try:
        ev = takvim_fn(now)
        if insan_etkinligi(ev, now):
            return {**out, "karar": "yok", "sebep": "takvimde-insan"}
        if planli_bosluk(ev, now):
            return {**out, "karar": "yok", "sebep": "takvimde-mola"}
        if neden == "dagilma" and ders_etkinligi(ev, now):
            return {**out, "karar": "yok", "sebep": "takvimde-ders"}
    except Exception as e:  # takvim okunamazsa uyarı gider; sebep günlüğe
        out["takvim_hata"] = f"{type(e).__name__}: {str(e)[:120]}"
    tur = "dagilma_sert" if neden == "dagilma" and seviye >= 2 else neden
    txt, i = metin(tur, m, state)
    return {**out, "karar": "gonder", "neden": neden, "tur": tur, "seviye": seviye, "varyant": i,
            "seri_bas": m["seri_bas"] if neden == "dagilma" else None, "metin": txt}


def gonder(txt: str) -> list[str]:
    errs = []
    for cmd in (["laptop-notify", "Odak", txt, "normal"], ["bp", "msg", "cfv-main", f"[odak-uyari] Tuna'ya: {txt}"]):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if p.returncode != 0:
                errs.append(f"{cmd[0]} rc={p.returncode}")
        except (OSError, subprocess.SubprocessError) as e:
            errs.append(f"{cmd[0]}: {type(e).__name__}")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="karar ver ve yaz, bildirim gönderme, durumu değiştirme")
    ap.add_argument("--simdi", help="bu anda değerlendir (yerel ISO; deneme için, --dry-run ile)")
    args = ap.parse_args(argv)
    now = (dt.datetime.fromisoformat(args.simdi).replace(tzinfo=DEFAULT_TZ) if args.simdi
           else dt.datetime.now(DEFAULT_TZ))
    if args.simdi and not args.dry_run:
        ap.error("--simdi yalnız --dry-run ile")
    p = SRC / "activity.jsonl"
    try:
        rows = read_tail(p)
        # activity.jsonl yalnız odak değişince değişir (rsync değişmeyeni atlar → ctime durur); current.json her
        # senkronda değişir: geliş anı ikisinin en yenisi
        geldi = None if args.simdi else max(gelis_ani(x) for x in (p, SRC / "current.json") if x.exists())
    except OSError as e:
        print(json.dumps({"karar": "yok", "sebep": f"kaynak yok: {e}"}, ensure_ascii=False))
        return 0
    if not args.simdi:
        rows = acik_pencere(rows, SRC / "current.json")
    state = load_state()
    cat = wa.Kategorici(wa.load_extra())
    res = karar(rows, now, state, cat, Hiyerarsi.from_bp(), geldi=geldi,
                girdi=None if args.simdi else tmux_son_girdi())
    if res["karar"] == "gonder" and not args.dry_run:
        res["hata"] = gonder(res["metin"])
        state.setdefault("gonderilen", []).append(
            {k: res[k] for k in ("zaman", "neden", "tur", "seviye", "varyant", "seri_bas", "olcum")})
    if not args.dry_run:
        state["son_tur"] = {k: v for k, v in res.items() if k != "metin"}
        save_state(state)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
