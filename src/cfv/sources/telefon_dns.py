"""Telefon DNS sorguları (raw/telefon-dns/<gün>/pano-*.json.gz, cfv.telefon_dns_cek) → telefon kullanımı olayları.

Kaynak: worktrack-pano günlük özeti; cihaz "telefon" (WireGuard wg1 istemcisi). Alanlar:
  cihazlar[telefon][kayıtlı alan adı][saat "0".."23"] = sorgu sayısı      (her zaman var)
  dk5[telefon][kayıtlı alan adı]["HH:MM"] = sorgu sayısı                  (varsa: 5 dk çözünürlük)
  gurultu[telefon][saat] = reklam/izleyici listesine (ads.conf) düşen sorgu sayısı
Bir günün birden çok kopyası varsa en yeni `uretim` kazanır. Saatler yerel (Europe/Istanbul).

Olaylar:
  telefon-uygulama  pencere × uygulama (dk5 varsa 5 dk, yoksa 1 sa)      <gün>T<HH:MM>:<uygulama>
  telefon-dns-gun   gün özeti: uygulama başına sorgu, arka plan, eşlenmemiş alanlar   <gün>:gun
REJİM: 2026-12-11'den itibaren (kısmi gün, 11:37; ilk tam gün 12 Ara) ev DNS kotası YouTube (googlevideo) trafiğini
günde ≈15 dk ile sınırlar (Instagram 15 dk, X 30 dk; telefon+laptop ortak sayaç; cfv-worktrack) ve aynı gün HackerTune
tamamen sunucu vekiline geçti (ders izleme artık googlevideo değil). O tarihten sonraki gün özetlerinde payload "rejim"
bu notları taşır: YouTube düşüşü kullanım düşüşü diye okunmasın (ölçülen izleme: cfv.sources.hackertune).
YAKLAŞIK: DNS sorgusu kullanım süresi değildir. iOS ve uygulamalar yanıtı önbellekler (TTL), açık duran bir uygulama
dakikalarca sorgu atmayabilir; arka planda yenilenen uygulama ekranda olmadan sorgu atar. Olay "bu pencerede bu
uygulama ağa çıktı" der, "ekrandaydı" demez.

Eşleme (EŞLEME/ARKA_PLAN) genel alan adlarıdır; kişisel veri değildir. Arka plan (Apple/Google sistem, CDN,
reklam/telemetri) olay üretmez, yalnız sayılır. Birden çok uygulamanın ortak CDN'i (fbcdn.net vb.) aynı pencerede
o uygulamalardan biri varsa ona yazılır, yoksa arka plan sayılır.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

from cfv.ingest import Batch
from cfv.sources.hackertune import rejim_notlari
from cfv.telefon_dns_cek import raw_dir
from cfv.timeutil import DEFAULT_TZ

IMPORTER = "cfv.sources.telefon_dns@1"
KIND = "telefon-dns"
CIHAZ = "telefon"
NOT = ("yaklaşık: DNS sorgusu sayısı, ekran süresi değil; önbellek (TTL) yüzünden açık uygulama sorgu atmayabilir, "
       "arka plandaki uygulama atabilir")
TOP_BILINMEYEN = 40

# uygulama → (kategori, alan adları). Alan adı kendisi ya da alt alanı eşleşir.
UYGULAMA: dict[str, tuple[str, tuple[str, ...]]] = {
    "instagram": ("sosyal", ("instagram.com", "cdninstagram.com", "ig.me", "threads.net", "threads.com")),
    "facebook": ("sosyal", ("facebook.com", "fb.com", "fb.me", "messenger.com")),
    "whatsapp": ("mesaj", ("whatsapp.com", "whatsapp.net", "wa.me")),
    "telegram": ("mesaj", ("telegram.org", "t.me", "telegram.me")),
    "discord": ("mesaj", ("discord.com", "discordapp.com", "discordapp.net", "discord.gg", "discord.media",
                          "discordcdn.com")),
    "youtube": ("video", ("youtube.com", "googlevideo.com", "ytimg.com", "youtu.be", "youtube-nocookie.com",
                          "youtubekids.com")),
    "tiktok": ("video", ("tiktok.com", "tiktokcdn.com", "tiktokv.com", "tiktokcdn-us.com", "byteoversea.com",
                         "ibytedtos.com", "muscdn.com")),
    "netflix": ("video", ("netflix.com", "nflxvideo.net", "nflximg.net", "nflxso.net", "nflxext.com")),
    "twitch": ("video", ("twitch.tv", "ttvnw.net", "jtvnw.net")),
    "x": ("sosyal", ("x.com", "twitter.com", "twimg.com", "t.co")),
    "reddit": ("sosyal", ("reddit.com", "redd.it", "redditmedia.com", "redditstatic.com")),
    "linkedin": ("sosyal", ("linkedin.com", "licdn.com")),
    "pinterest": ("sosyal", ("pinterest.com", "pinimg.com")),
    "snapchat": ("sosyal", ("snapchat.com", "sc-cdn.net", "snapkit.com")),
    "spotify": ("muzik", ("spotify.com", "scdn.co", "spotifycdn.com")),
    "getir": ("alisveris", ("getir.com", "getirapi.com")),
    "yemeksepeti": ("alisveris", ("yemeksepeti.com", "yemeksepeti.net")),
    "trendyol": ("alisveris", ("trendyol.com", "dsmcdn.com", "trendyol-milla.com")),
    "hepsiburada": ("alisveris", ("hepsiburada.com", "hepsiburada.net", "hepsiglobal.com")),
    "amazon": ("alisveris", ("amazon.com", "amazon.com.tr", "media-amazon.com", "ssl-images-amazon.com")),
    "sahibinden": ("alisveris", ("sahibinden.com", "shbdn.com")),
    "moovit": ("ulasim", ("moovitapp.com", "moovit.com")),
    "uber": ("ulasim", ("uber.com", "ubercdn.com")),
    "bitaksi": ("ulasim", ("bitaksi.com",)),
    "google-haritalar": ("ulasim", ("maps.google.com", "maps.googleapis.com")),
    "denizbank": ("banka", ("denizbank.com", "fastpay.com.tr")),
    "garanti": ("banka", ("garantibbva.com.tr", "garanti.com.tr")),
    "isbank": ("banka", ("isbank.com.tr", "maximum.com.tr")),
    "akbank": ("banka", ("akbank.com", "akbank.com.tr")),
    "yapikredi": ("banka", ("yapikredi.com.tr", "worldcard.com.tr")),
    "ziraat": ("banka", ("ziraatbank.com.tr", "ziraat.com.tr")),
    "vakifbank": ("banka", ("vakifbank.com.tr",)),
    "halkbank": ("banka", ("halkbank.com.tr",)),
    "qnb-enpara": ("banka", ("qnbfinansbank.com", "qnb.com.tr", "enpara.com")),
    "papara": ("banka", ("papara.com",)),
    "chatgpt": ("yapay-zeka", ("chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com")),
    "claude": ("yapay-zeka", ("claude.ai", "claude.com", "anthropic.com")),
    "gemini": ("yapay-zeka", ("gemini.google.com",)),
    "github": ("gelistirme", ("github.com", "githubusercontent.com", "githubassets.com")),
    "duolingo": ("ogrenme", ("duolingo.com",)),
    "wikipedia": ("okuma", ("wikipedia.org", "wikimedia.org")),
    "medium": ("okuma", ("medium.com",)),
    "google-arama": ("arama", ("google.com.tr",)),
    "speedtest": ("arac", ("speedtest.net", "ooklaserver.net")),
    "gmail": ("iletisim", ("mail.google.com", "inbox.google.com")),
    "outlook": ("iletisim", ("outlook.com", "office.com", "live.com")),
    "zoom": ("iletisim", ("zoom.us", "zoom.com")),
}

# Birden çok uygulamanın ortak CDN'i: pencerede bu uygulamalardan biri varsa (ilk bulunan) ona yazılır.
ORTAK: dict[str, tuple[str, ...]] = {
    "fbcdn.net": ("instagram", "facebook", "whatsapp"),
    "facebook.net": ("instagram", "facebook", "whatsapp"),
    "fbsbx.com": ("instagram", "facebook", "whatsapp"),
    "ggpht.com": ("youtube",),
    "googleusercontent.com": ("youtube",),
}

# Kullanıcı eylemi söylemeyen alanlar: işletim sistemi, Google/Apple altyapısı, CDN, sertifika, reklam/telemetri.
ARKA_PLAN: tuple[str, ...] = (
    # Apple sistem
    "apple.com", "icloud.com", "icloud-content.com", "aaplimg.com", "cdn-apple.com", "mzstatic.com",
    "apple-dns.net", "apple-cloudkit.com", "apple-livephotoskit.com", "safebrowsing.apple", "apple",
    "itunes-nocookie.com", "itunes.com", "me.com",
    # Google altyapı
    "google.com", "gstatic.com", "googleapis.com", "gvt1.com", "gvt2.com", "gvt3.com", "1e100.net",
    "withgoogle.com", "recaptcha.net", "googleadservices.com", "google",
    # CDN / ağ / sertifika / zaman
    "akamai.net", "akamaiedge.net", "akamaihd.net", "akahost.net", "akadns.net", "edgekey.net", "edgesuite.net",
    "cloudfront.net", "cloudflare.com", "cloudflare.net", "cloudflare-dns.com", "fastly.net", "fastlylb.net",
    "azureedge.net", "azurefd.net", "amazonaws.com", "mncdn.com", "cdnst.net", "jsdelivr.net", "website-files.com",
    "digicert.com", "letsencrypt.org", "lencr.org", "sectigo.com", "globalsign.com", "pki.goog",
    "resolver.arpa", "arpa", "ntp.org", "turk.net", "vodafone.com.tr", "turkcell.com.tr", "turktelekom.com.tr",
    "euronet.net.tr",
    # reklam / ölçüm / telemetri / SDK
    "app-measurement.com", "app-analytics-services.com", "crashlytics.com", "firebaseio.com",
    "firebaselogging-pa.googleapis.com", "googletagmanager.com", "google-analytics.com", "doubleclick.net",
    "googlesyndication.com", "adtrafficquality.google", "onetrust.com", "cookielaw.org", "appsflyer.com",
    "appsflyersdk.com", "onelink.me", "adjust.com", "branch.io", "app.link", "revenuecat.com", "netmera.com",
    "appcenter.ms", "sentry.io", "id5-tech.io", "liadm.com", "rlcdn.com", "ttdcdn.org", "adsrvr.org", "criteo.com",
    "criteo.net", "hubspotonwebflow.com", "hubspot.com", "hs-analytics.net", "marketingcloudapis.com",
    "igodigital.com", "usebutton.com", "trackcmp.net", "segment.io", "segment.com", "mixpanel.com",
    "amplitude.com", "braze.com", "onesignal.com", "localizecdn.com", "zendesk.com", "intercom.io",
    "scorecardresearch.com", "unity3d.com", "applovin.com", "moatads.com", "taboola.com", "outbrain.com",
)


def _eslesir(ad: str, alan: str) -> bool:
    return ad == alan or ad.endswith("." + alan)


def _index() -> list[tuple[str, str]]:
    """(alan, uygulama) — uzun alan önce (maps.google.com, google.com'dan önce denensin)."""
    rows = [(a, u) for u, (_, alanlar) in UYGULAMA.items() for a in alanlar]
    return sorted(rows, key=lambda r: -len(r[0]))


_IDX = _index()
_ARKA = sorted(ARKA_PLAN, key=len, reverse=True)


def sinif(ad: str) -> tuple[str, str | None]:
    """Alan adı → ('uygulama', ad) | ('ortak', cdn) | ('arka', None) | ('bilinmeyen', None)."""
    ad = ad.lower().rstrip(".")
    for alan, u in _IDX:
        if _eslesir(ad, alan):
            return "uygulama", u
    for alan in ORTAK:
        if _eslesir(ad, alan):
            return "ortak", alan
    for alan in _ARKA:
        if _eslesir(ad, alan):
            return "arka", None
    return "bilinmeyen", None


# ---- ham veri ----------------------------------------------------------------------------------------------

def _read(p: Path) -> dict | None:
    try:
        doc = json.loads(gzip.decompress(p.read_bytes()))
    except (OSError, ValueError, EOFError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("cihazlar"), dict) else None


def load(root: Path | None = None) -> dict:
    """{'gunler': {gün: belge (en yeni uretim)}, 'stats': {...}}."""
    root = root or raw_dir()
    if not root.is_dir():
        raise FileNotFoundError(root)
    gunler, bozuk, kopya = {}, 0, 0
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        docs = []
        for p in sorted(d.glob("pano-*.json.gz")):
            doc = _read(p)
            if doc is None or doc.get("tarih") != d.name:
                bozuk += 1
                continue
            docs.append(doc)
        kopya += len(docs)
        if docs:
            gunler[d.name] = max(docs, key=lambda x: str(x.get("uretim") or ""))
    return {"gunler": gunler, "stats": {"gun": len(gunler), "kopya": kopya, "bozuk": bozuk}}


def pencereler(doc: dict, cihaz: str = CIHAZ) -> tuple[int, dict[str, Counter]]:
    """(pencere dakikası, {"HH:MM": Counter(alan → sorgu)}) — dk5 varsa 5 dk, yoksa saatlik."""
    dk5 = (doc.get("dk5") or {}).get(cihaz)
    out: dict[str, Counter] = defaultdict(Counter)
    if isinstance(dk5, dict) and dk5:
        for alan, hs in dk5.items():
            for hm, n in (hs or {}).items():
                out[hm][alan] += int(n)
        return 5, dict(out)
    for alan, hs in (doc.get("cihazlar", {}).get(cihaz) or {}).items():
        for h, n in (hs or {}).items():
            out[f"{int(h):02d}:00"][alan] += int(n)
    return 60, dict(out)


def ata(sayac: Counter) -> tuple[dict[str, Counter], int, Counter]:
    """Bir pencerenin alan sayıları → ({uygulama: Counter(alan)}, arka plan sorgu, bilinmeyen Counter)."""
    app: dict[str, Counter] = defaultdict(Counter)
    ortak: list[tuple[str, str, int]] = []
    arka = 0
    bilinmeyen = Counter()
    for alan, n in sayac.items():
        s, u = sinif(alan)
        if s == "uygulama":
            app[u][alan] += n
        elif s == "ortak":
            ortak.append((alan, u, n))
        elif s == "arka":
            arka += n
        else:
            bilinmeyen[alan] += n
    for alan, cdn, n in ortak:
        hedef = next((u for u in ORTAK[cdn] if u in app), None)
        if hedef:
            app[hedef][alan] += n
        else:
            arka += n
    return dict(app), arka, bilinmeyen


# ---- ingest ------------------------------------------------------------------------------------------------

def _local(gun: str, hm: str) -> dt.datetime:
    h, m = (int(x) for x in hm.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(gun), dt.time(h, m), DEFAULT_TZ)


def _off(t: dt.datetime) -> int:
    return int(t.utcoffset().total_seconds() // 60)


def ingest(conn, root: Path | None = None) -> dict:
    root = root or raw_dir()
    data = load(root)
    gunler = {g: d for g, d in data["gunler"].items() if (d.get("cihazlar") or {}).get(CIHAZ)}
    if not gunler:
        raise FileNotFoundError(f"{root}: '{CIHAZ}' cihazlı pano kopyası yok")
    b = Batch(conn, KIND, root, IMPORTER, snapshot=max(str(d.get("uretim") or "")[:10] for d in gunler.values()))
    st = dict(data["stats"])
    cnt = Counter()
    for gun, doc in sorted(gunler.items()):
        dk, pen = pencereler(doc)
        gun_app: Counter = Counter()
        gun_pencere: Counter = Counter()
        gun_arka = 0
        gun_bil: Counter = Counter()
        for hm, sayac in sorted(pen.items()):
            apps, arka, bil = ata(sayac)
            gun_arka += arka
            gun_bil.update(bil)
            start = _local(gun, hm)
            for u, alanlar in sorted(apps.items()):
                n = sum(alanlar.values())
                gun_app[u] += n
                gun_pencere[u] += 1
                b.event(f"{gun}T{hm}:{u}", "telefon-uygulama", start, end=start + dt.timedelta(minutes=dk),
                        tz_offset_min=_off(start), time_quality="approx", title=f"Telefon: {u}",
                        payload={"uygulama": u, "kategori": UYGULAMA[u][0], "sorgu": n,
                                 "alanlar": dict(alanlar.most_common()), "pencere_dk": dk,
                                 "kaynak": "worktrack-pano", "not": NOT})
                cnt["telefon-uygulama"] += 1
        gurultu = sum(int(v) for v in ((doc.get("gurultu") or {}).get(CIHAZ) or {}).values())
        start = _local(gun, "00:00")
        rejim = {"rejim": rj} if (rj := rejim_notlari(gun)) else {}
        b.event(f"{gun}:gun", "telefon-dns-gun", start, tz_offset_min=_off(start), time_quality="day", day=gun,
                title="Telefon DNS günü: " + ", ".join(u for u, _ in gun_app.most_common(3)),
                payload={**rejim, "uygulama_sorgu": dict(gun_app.most_common()),
                         "uygulama_pencere": dict(gun_pencere.most_common()), "pencere_dk": dk,
                         "arka_plan_sorgu": gun_arka, "reklam_listesi_sorgu": gurultu,
                         "eslenmemis_sorgu": sum(gun_bil.values()),
                         "eslenmemis": dict(gun_bil.most_common(TOP_BILINMEYEN)),
                         "uretim": doc.get("uretim"), "kaynak": "worktrack-pano", "not": NOT})
        cnt["telefon-dns-gun"] += 1
        cnt["dk5_gun" if dk == 5 else "saatlik_gun"] += 1
    st.update(cnt)
    st["olay"] = b.count
    return st
