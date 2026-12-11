"""HackerTune izleme oturumları (raw/hackertune/<gün>/izleme-*.json.gz, cfv.hackertune_cek) → video-izleme olayları.

Kaynak: ht.tunapro.xyz'nin (HackerTune, sahibi bp agentı `youtube`) kendi `watch` tablosu. Oynatıcı ~15 sn'de bir
gerçekten oynayan saniyeyi gönderir; aynı kullanıcı + video + kip (video/ses) 30 dk içinde sürerse aynı oturuma eklenir.
Bu bir ÖLÇÜMDÜR: pencere başlığından (worktrack) ya da DNS'ten (telefon-dns) yapılan tahminden temiz.
Alanlar (oturum başına): id, vid, mod (video|audio), baslangic/guncelleme (unix sn), konum_sn, video_sure_sn,
izlenen_sn (oynayan), arka_plan_sn (sayfa gizliyken/ekran kapalı çalan), cihaz (UA'dan: iphone|android|mac|
windows|linux|?), baslik, kanal, ht_kaynak (ht|sub|search|pick), icerik_turu (HT kartı: lecture|explainer|talk…).
Yalnız Tuna'nın uid'leri alınır (<CFV_DATA>/config/hackertune.json, repo dışı); sitenin öbür kullanıcıları girmez.

Ders mi: worktrack'in video-ders kuralı AYNEN (cfv.worktrack_analiz: EGITIM işaretleri + kategori.json kişisel kuralları
+ öğrenme listesi ogrenme.json). Başlık "<başlık> - <kanal> - YouTube" diye tarayıcı penceresi gibi kurulup aynı
sınıflayıcıya verilir; kanal adı da eklenir (pencere başlığında yoktur, burada var). video-ders → ders, gerisi video.
HT kartının icerik_turu yalnız payload'da durur, sınıflamaya girmez (tutarlılık: /zaman ile odak uyarısı aynı kuralı görür).

REJİM (yorum notu): 2026-12-13'ten itibaren ev DNS kotası telefonun googlevideo (YouTube) trafiğini günde ≈15 dk ile
sınırlar (telefon+laptop ortak; cfv-worktrack, /srv/worktrack/kota); ht.tunapro.xyz kotaya girmez. telefon-dns'teki
YouTube düşüşü ve buradaki olası artış "kullanım değişti" diye okunmamalı.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
from pathlib import Path

from cfv import db
from cfv.ingest import Batch
from cfv.timeutil import DEFAULT_TZ

IMPORTER = "cfv.sources.hackertune@1"
KIND = "hackertune"
OLAY = "video-izleme"
KURAL_SURUM = 1

# Kural/ortam değişiklikleri: karşılaştırmalarda "davranış değişti" diye okunmasın (kod tarafında ortak bir rejim
# listesi yok; bu yalnız bu kaynağın ve telefon-dns'in notu). Tarih dahil, o günden itibaren.
REJIM = (
    ("2026-12-13", "yt-kota", "ev DNS kotası: telefonun googlevideo (YouTube) trafiği günde ≈15 dk ile sınırlı "
                              "(telefon+laptop ortak; Instagram 15 dk, X 30 dk); YouTube düşüşü kullanım düşüşü değil. "
                              "ht.tunapro.xyz kotaya girmez"),
)


def raw_dir() -> Path:
    return db.data_dir() / "raw" / "hackertune"


def rejim_notlari(gun: str) -> list[dict]:
    return [{"tarih": t, "ad": a, "not": n} for t, a, n in REJIM if gun >= t]


# ---- cihaz -------------------------------------------------------------------------------------------------

def cihaz(ua: str | None) -> str:
    u = (ua or "").lower()
    if not u:
        return "?"
    for anahtar, ad in (("iphone", "iphone"), ("ipad", "ipad"), ("android", "android"), ("macintosh", "mac"),
                        ("windows", "windows"), ("linux", "linux"), ("cros", "linux")):
        if anahtar in u:
            return ad
    return "?"


def telefon_mu(c: str) -> bool:
    return c in {"iphone", "android"}


# ---- ham veri ----------------------------------------------------------------------------------------------

def _read(p: Path) -> dict | None:
    try:
        doc = json.loads(gzip.decompress(p.read_bytes()))
    except (OSError, ValueError, EOFError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("oturumlar"), list) else None


def load(root: Path | None = None) -> dict:
    """{'gunler': {gün: belge (en yeni uretim)}, 'stats': {...}}. Append-only kopyalar; en yeni üretim kazanır."""
    root = root or raw_dir()
    if not root.is_dir():
        raise FileNotFoundError(root)
    gunler, bozuk, kopya = {}, 0, 0
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        docs = []
        for p in sorted(d.glob("izleme-*.json.gz")):
            doc = _read(p)
            if doc is None or doc.get("tarih") != d.name:
                bozuk += 1
                continue
            docs.append(doc)
        kopya += len(docs)
        if docs:
            gunler[d.name] = max(docs, key=lambda x: str(x.get("uretim") or ""))
    return {"gunler": gunler, "stats": {"gun": len(gunler), "kopya": kopya, "bozuk": bozuk}}


def oturumlar(data: dict) -> list[dict]:
    out = []
    for _, doc in sorted(data["gunler"].items()):
        out += [o for o in doc["oturumlar"] if isinstance(o, dict) and o.get("baslangic") is not None]
    return sorted(out, key=lambda o: (o["baslangic"], o.get("id") or 0))


# ---- ders sınıflaması --------------------------------------------------------------------------------------

class Siniflayici:
    """worktrack video-ders kuralı (kategori.json + öğrenme listesi + EGITIM). ders(o) → bool."""

    SINIF = "google-chrome"   # tarayıcı kuralları devreye girsin

    def __init__(self, extra: list[dict] | None = None):
        from cfv import worktrack_analiz as wa
        self.kat = wa.Kategorici(wa.load_extra() if extra is None else extra)

    @staticmethod
    def metin(o: dict) -> str:
        parca = [re.sub(r"\s+", " ", str(o.get(k) or "")).strip() for k in ("baslik", "kanal")]
        return " - ".join([p for p in parca if p] + ["YouTube"])

    def kategori(self, o: dict) -> str:
        return "video-ders" if self.kat(self.SINIF, self.metin(o)) == "video-ders" else "video"

    def ders(self, o: dict) -> bool:
        return self.kategori(o) == "video-ders"


# ---- ingest ------------------------------------------------------------------------------------------------

def _t(ts: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(float(ts), DEFAULT_TZ)


def ingest(conn, root: Path | None = None, sinif: Siniflayici | None = None) -> dict:
    root = root or raw_dir()
    data = load(root)
    if not data["gunler"]:
        raise FileNotFoundError(f"{root}: izleme kopyası yok")
    sinif = sinif or Siniflayici()
    b = Batch(conn, KIND, root, IMPORTER, snapshot=max(str(d.get("uretim") or "")[:10] for d in data["gunler"].values()))
    st = dict(data["stats"])
    ders_sn = top_sn = 0.0
    for o in oturumlar(data):
        start = _t(o["baslangic"])
        end = _t(max(float(o.get("guncelleme") or o["baslangic"]), float(o["baslangic"])))
        sn = float(o.get("izlenen_sn") or 0)
        kat = sinif.kategori(o)
        top_sn += sn
        ders_sn += sn if kat == "video-ders" else 0
        gun = start.date().isoformat()
        payload = {"kanal": o.get("kanal"), "vid": o.get("vid"), "izlenen_sn": round(sn, 1),
                   "izlenen_dk": round(sn / 60, 2), "arka_plan_sn": round(float(o.get("arka_plan_sn") or 0), 1),
                   "mod": o.get("mod"), "cihaz": o.get("cihaz"), "konum_sn": o.get("konum_sn"),
                   "video_sure_sn": o.get("video_sure_sn"), "ht_kaynak": o.get("ht_kaynak"),
                   "icerik_turu": o.get("icerik_turu"), "kategori": kat, "ders": kat == "video-ders",
                   "kural_surum": KURAL_SURUM, "kaynak": "hackertune-watch",
                   "not": "ölçüm: oynatıcının bildirdiği oynayan saniye; başlangıç–bitiş arası duraklama içerebilir"}
        if rj := rejim_notlari(gun):
            payload["rejim"] = rj
        eid = b.event(f"ht:{o.get('id')}", OLAY, start, end=end, tz_offset_min=int(start.utcoffset().total_seconds() // 60),
                      title=o.get("baslik") or o.get("vid"), payload=payload)
        b.tag(eid, "ders" if kat == "video-ders" else "video", "hackertune")
    st.update({"olay": b.count, "izlenen_dk": round(top_sn / 60, 1), "ders_dk": round(ders_sn / 60, 1)})
    return st
