"""cfv-site HTTP sunucusu (stdlib). Yalnız 127.0.0.1 dinler; dışa açma kararı Tuna'da.

    src/site/cfv-site serve            # 127.0.0.1:3050 (CFV_SITE_HOST / CFV_SITE_PORT)
    src/site/cfv-site set-password     # şifre (getpass), yalnız hash saklanır

Oturumsuz açılabilen yalnız: GET /login, POST /login, GET /robots.txt. Geri kalan her yol
(sayfa, JS/CSS, API, fotoğraf, küçük resim) oturum ister; yoksa 303 /login ya da 401, gövdede veri yok.

Gerçek veri (CFV_SITE_REQUIRE_SYNTHETIC kapalı, Tuna kararı 2026-12-04) YALNIZ şifre dosyası varken açılır:
şifre yoksa giriş 503, oturum geçersiz, Store.model() NotSynthetic (503) — hiçbir uç gerçek veri dönmez.

Oturumsuz ayrıca: /static/{tokens.css,temel.css,favicon.svg,font/*} (giriş sayfası stili; veri yok).

Sayfalar (Faz 1 kabuğu: 4 sekme): /  Bugün (kokpit) · /gun/<tarih>  geçmiş gün · /?eski=1  eski Özet (3 hafta) ·
/hafta[/<yıl>-W<n>]  başlık + hedef tablosu + 7 gün · /kesif  giriş karoları · /saglik  sağlık · /zaman  zaman çizgisi + eşleşmeler ·
/ayrinti/bugun-model-vs-ben.html, /ayrinti/boyle-devam-edersen.html  gelecek paneli (gerçek veri modunda) ·
/veri  veri haritası (cfv-main üretir: CFV_SITE_VERI tek dosya; sağlık sayıları içerir → yalnız gerçek modda, girişle).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cfv import db
from cfv_site import auth as authmod
from cfv_site import kabuk, kayit, kokpit, ozet, ozet_veri, saglik
from cfv_site.data import NotSynthetic, Store

STATIC = Path(__file__).parent / "static"
STATIC_FILES = {"app.js": "text/javascript", "style.css": "text/css", "saglik.css": "text/css", "ozet.css": "text/css",
                "ozet.js": "text/javascript", "d3-force.bundle.min.js": "text/javascript",
                "tokens.css": "text/css", "temel.css": "text/css", "kokpit.css": "text/css", "hafta.css": "text/css", "tablo.css": "text/css",
                "ayarlar.css": "text/css", "ayarlar.js": "text/javascript", "kesif.css": "text/css",
                "kokpit.js": "text/javascript", "bicim.js": "text/javascript", "favicon.svg": "image/svg+xml",
                "plan.css": "text/css", "plan.js": "text/javascript",
                "vendor/number-flow-0.6.2.min.js": "text/javascript",
                "font/hanken-grotesk-latin.woff2": "font/woff2", "font/hanken-grotesk-latin-ext.woff2": "font/woff2"}
# oturumsuz da sunulur: giriş sayfasının stili (veri içermez)
STATIC_ACIK = {"tokens.css", "temel.css", "favicon.svg", "font/hanken-grotesk-latin.woff2",
               "font/hanken-grotesk-latin-ext.woff2"}
GUN_YOL = re.compile(r"^/gun/(\d{4}-\d{2}-\d{2})$")
PLAN_YOL = re.compile(r"^/plan/(\d{4}-\d{2}-\d{2})$")
HAFTA_YOL = re.compile(r"^/hafta/(\d{4}-W\d{2})$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
THUMB_SIZES = (240, 720)
_thumb_sem = threading.Semaphore(2)  # /mnt/depo1 SMR: aynı anda en çok 2 dönüştürme

CSP_APP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
           "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
# kabuk sayfaları: SSR konumlar style="left:…" taşır → yalnız öznitelik stili serbest (öğe stili 'self')
CSP_KABUK = ("default-src 'self'; img-src 'self' data:; style-src 'self'; style-src-attr 'unsafe-inline'; "
             "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def csp_kokpit(nonce: str) -> str:
    """Bugün: NumberFlow gölge DOM'una <style nonce> ekler; SSR konumlar style özniteliğinde."""
    return (f"default-src 'self'; img-src 'self' data:; style-src 'self' 'nonce-{nonce}'; "
            f"style-src-elem 'self' 'nonce-{nonce}'; style-src-attr 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def simdi_al():
    """Şimdiki an (önizleme/test bunu değiştirir)."""
    import datetime as _dt

    from cfv.timeutil import DEFAULT_TZ
    return _dt.datetime.now(DEFAULT_TZ)


# gelecek paneli sayfaları tek dosya (gömülü stil + font); script yok
CSP_PANEL = ("default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; "
             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
VERI_VARSAYILAN = "/srv/cfv/veri-haritasi/tam/index.tek.html"   # cfv-main: topla.py + uret.py + site-paketle
PANEL_SAYFA = {"bugun-model-vs-ben.html": "gelecek", "boyle-devam-edersen.html": "gidis"}
KAPALI_HTML = ("<!doctype html><meta charset=utf-8><title>CFV</title><p>Bu sayfa örnek veri modunda kapalı "
               "(gerçek veri gerektirir). <a href=\"/\">Özet</a></p>")


def thumbs_dir() -> Path:
    return Path(os.environ.get("CFV_SITE_THUMBS", db.data_dir() / "processed" / "site-thumbs"))


def allowed_origins() -> set[str]:
    port = os.environ.get("CFV_SITE_PORT", "3050")
    default = f"https://cfv.tunapro.xyz,http://127.0.0.1:{port},http://localhost:{port}"
    return {o.strip() for o in os.environ.get("CFV_SITE_ORIGINS", default).split(",") if o.strip()}


LOGIN_HTML = """<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>CFV · giriş</title><link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/tokens.css"><link rel="stylesheet" href="/static/temel.css"></head>
<body><main class="giris"><form method="post" action="/login" class="{sinif}"><h1><svg class="logo" viewBox="0 0 24 24"
aria-hidden="true"><circle cx="12" cy="12" r="8.5" class="logo-iz"/><path d="M12 3.5a8.5 8.5 0 1 1-8.1 11" class="logo-dolu"/>
</svg>CFV</h1><label for="sifre" class="etiket">Şifre</label>
<input id="sifre" type="password" name="password" autocomplete="current-password" autofocus required>{msg}
<button class="dugme birincil">Giriş</button></form></main></body></html>"""

NOT_CONFIGURED = """<!doctype html><meta charset="utf-8"><meta name="robots" content="noindex">
<title>CFV</title><p>Şifre ayarlanmamış.</p>"""


class App:
    def __init__(self, store: Store | None = None, auth: authmod.Auth | None = None):
        self.store = store or Store()
        self.auth = auth or authmod.Auth()
        self.origins = allowed_origins()
        if not self.store.require_synthetic:          # gerçek veri: şifre dosyası yoksa model hiç açılmaz
            self.store.kapi = self.auth.configured

    def gercek_acik(self) -> bool:
        return not self.store.require_synthetic and self.auth.configured()


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        server_version = "cfv-site"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        # ---------------------------------------------------------- yardımcılar
        def log_request(self, code="-", size="-"):
            # sorgu dizesi (arama kelimesi, kişi adı) loglanmaz
            path = urlsplit(self.path).path
            dur = (time.monotonic() - getattr(self, "_t0", time.monotonic())) * 1000
            sys.stderr.write(f"{self.command} {path} {code} {dur:.0f}ms\n")

        def log_message(self, fmt, *args):
            pass

        def client_ip(self) -> str:
            ip = self.client_address[0]
            real = self.headers.get("X-Real-IP")
            if ip in ("127.0.0.1", "::1") and real:
                return real.strip()[:64]
            return ip

        def token(self) -> str | None:
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            try:
                c = cookies.SimpleCookie(raw)
            except cookies.CookieError:
                return None
            m = c.get(authmod.COOKIE)
            return m.value if m else None

        def send(self, code: int, body: bytes = b"", ctype: str = "text/plain; charset=utf-8",
                 headers: dict | None = None, cache: str = "no-store", csp: str = CSP_APP):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            # X-Robots-Tag ve HSTS nginx vhost'unda (çift gelmesin); uygulamada robots.txt + <meta robots> kalır.
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", csp)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, obj, code: int = 200):
            self.send(code, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(),
                      "application/json; charset=utf-8")

        def redirect(self, to: str, headers: dict | None = None):
            self.send(303, b"", headers={"Location": to, **(headers or {})})

        def deny(self, path: str):
            if path == "/" or (self.headers.get("Accept", "").startswith("text/html") and not path.startswith("/api/")):
                self.redirect("/login")
            else:
                self.send(401, b'{"error":"giris"}', "application/json")

        def same_origin(self) -> bool:
            """CSRF: POST yalnız bu siteden. Sec-Fetch-Site varsa 'same-origin' olmalı; Origin varsa
            (ve 'null' değilse) izinli listede olmalı; ikisi de yoksa ret."""
            origin = self.headers.get("Origin")
            site = self.headers.get("Sec-Fetch-Site")
            ok = True
            if site is not None and site != "same-origin":
                ok = False
            if origin not in (None, "null") and origin not in app.origins:
                ok = False
            if site is None and origin in (None, "null"):
                ok = False
            if not ok:
                sys.stderr.write(f"origin_rejected origin={(origin or '-')[:80]} site={site or '-'}\n")
            return ok

        def read_body(self, limit: int = 65536) -> bytes:
            """Gövde her POST'ta baştan okunur: erken yanıtta kalan baytlar bağlantıyı bozmasın."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > limit:
                self.close_connection = True
                return b""
            return self.rfile.read(n) if n else b""

        # ---------------------------------------------------------- yönlendirme
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            self._t0 = time.monotonic()
            u = urlsplit(self.path)
            path, q = u.path, {k: v[-1] for k, v in parse_qs(u.query).items()}
            try:
                if path == "/robots.txt":
                    return self.send(200, b"User-agent: *\nDisallow: /\n", cache="public, max-age=86400")
                if path == "/login":
                    return self.login_page(q)
                if path.startswith("/static/") and path[len("/static/"):] in STATIC_ACIK:
                    return self.static(path[len("/static/"):])
                if not app.auth.valid(self.token()):
                    return self.deny(path)
                return self.authed_get(path, q)
            except (ValueError, KeyError):
                return self.json({"error": "istek"}, 400)
            except NotSynthetic:
                sys.stderr.write("REDDEDİLDİ: veri kapalı (sentetik değil ya da gerçek veri modunda şifre yok)\n")
                return self.json({"error": "veri yok"}, 503)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"hata {path}: {type(e).__name__}\n")
                return self.json({"error": "sunucu"}, 500)

        def do_POST(self):
            self._t0 = time.monotonic()
            path = urlsplit(self.path).path
            self._body = self.read_body()
            try:
                if not self.same_origin():
                    return self.send(403, b"origin")
                if path == "/login":
                    return self.login_post()
                if path == "/logout":
                    app.auth.revoke(self.token())
                    return self.redirect("/login", {"Set-Cookie": f"{authmod.COOKIE}=; Path=/; Secure; HttpOnly; "
                                                                  f"SameSite=Lax; Max-Age=0"})
                if not app.auth.valid(self.token()):
                    return self.send(401, b'{"error":"giris"}', "application/json")
                data = json.loads(self._body or b"{}")
                return self.authed_post(path, data)
            except NotSynthetic:
                return self.json({"error": "veri yok"}, 503)
            except (ValueError, KeyError, TypeError) as e:
                # yalnız doğrulama mesajı (kısa, sabit sözcük: "kat", "kısa blok", "aralık"…); veri değeri yok
                return self.json({"error": "istek", "hata": str(e)[:40] if isinstance(e, ValueError) else ""}, 400)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"hata {path}: {type(e).__name__}\n")
                return self.json({"error": "sunucu"}, 500)

        # ---------------------------------------------------------- giriş
        def login_page(self, q):
            if not app.auth.configured():
                return self.send(503, NOT_CONFIGURED.encode(), "text/html; charset=utf-8")
            if app.auth.valid(self.token()):
                return self.redirect("/")
            msg = {"1": '<p class="hata-metni">Şifre yanlış.</p>',
                   "2": '<p class="hata-metni">Çok fazla deneme. Biraz sonra tekrar dene.</p>'}.get(q.get("e"), "")
            page = LOGIN_HTML.format(msg=msg, sinif="hata" if msg else "").encode()
            csp = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; form-action 'self'; "
                   "frame-ancestors 'none'; base-uri 'none'")
            self.send(200, page, "text/html; charset=utf-8", csp=csp)

        def login_post(self):
            # Şifre ayarlanmamışsa gövdeye bakmadan ret (gövde yalnız bağlantı çerçevesi için okundu).
            # Şifre yalnız `cfv-site set-password` (terminal/getpass) ile konur; HTTP'den ayarlanamaz.
            if not app.auth.configured():
                return self.send(503, NOT_CONFIGURED.encode(), "text/html; charset=utf-8")
            ip = self.client_ip()
            if app.auth.locked(ip):
                return self.redirect("/login?e=2")
            pw = parse_qs(self._body[:4096].decode("utf-8", "replace")).get("password", [""])[-1]
            tok = app.auth.login(ip, pw)
            if not tok:
                return self.redirect("/login?e=2" if app.auth.locked(ip) else "/login?e=1")
            cookie = (f"{authmod.COOKIE}={tok}; Path=/; Secure; HttpOnly; SameSite=Lax; "
                      f"Max-Age={authmod.SESSION_DAYS * 86400}")
            self.redirect("/", {"Set-Cookie": cookie})

        # ---------------------------------------------------------- oturumlu
        def authed_get(self, path: str, q: dict):
            s = app.store
            pm = PLAN_YOL.match(path)
            if path == "/gun/yarin" or pm:
                return self.plan_sayfa(pm)
            gm = GUN_YOL.match(path)
            if (path == "/" and q.get("eski") != "1") or gm or path in ("/api/kokpit", "/api/simdi"):
                return self.kokpit(path, q, gm)
            if path in ("/hafta", "/kesif") or HAFTA_YOL.match(path):
                return self.kabuk_sayfa(path)
            if path == "/ayarlar":
                from cfv_site import ayarlar_sayfa
                sent = self.veri_acik()
                return self.send(200, ayarlar_sayfa.sayfa(sent, simdi_al()).encode(), "text/html; charset=utf-8",
                                 cache="private, no-store", csp=CSP_KABUK)
            if path == "/" or path.startswith("/api/ozet"):
                sent = s.require_synthetic
                if not sent and not app.gercek_acik():
                    raise NotSynthetic("şifre yok")
                if path == "/":
                    ctx = onbellek(("ctx", sent), 60, lambda: ozet.topla(sentetik=sent))
                    cn = onbellek(("canli", sent), 50, lambda: ozet_veri.canli(sentetik=sent))
                    hr = onbellek(("harita", sent), 600, lambda: ozet_veri.harita(sent, ctx["bugun"]))
                    v = ozet_veri.veri(ctx, cn, hr)
                    return self.send(200, ozet.sayfa(ctx, v).encode(), "text/html; charset=utf-8",
                                     cache="private, no-store")
                if path == "/api/ozet/bugun":
                    return self.json(onbellek(("canli", sent), 50, lambda: ozet_veri.canli(sentetik=sent)))
                if path == "/api/ozet/gun":
                    import datetime as _dt
                    g = _dt.date.fromisoformat(q.get("g", ""))           # bozuk tarih → ValueError → 400
                    return self.json(onbellek(("gun", sent, g), 60, lambda: ozet_veri.gun_detay(g, sent)))
                return self.json({"error": "yok"}, 404)
            if path in ("/zaman", "/index.html"):
                metin = kabuk.enjekte((STATIC / "index.html").read_text(encoding="utf-8"), "kesif", css_ekle=True)
                return self.send(200, metin.encode(), "text/html; charset=utf-8", cache="private, no-cache",
                                 csp=CSP_KABUK)
            if path.startswith("/ayrinti/") and path[len("/ayrinti/"):] in PANEL_SAYFA:
                if not app.gercek_acik():
                    return self.kapali()
                metin = kabuk.enjekte(panel_sayfa(PANEL_SAYFA[path[len("/ayrinti/"):]]), "kesif", css_ekle=False)
                return self.send(200, metin.encode(), "text/html; charset=utf-8", cache="private, no-store",
                                 csp=CSP_PANEL)
            if path.startswith("/static/"):
                return self.static(path[len("/static/"):])
            if path == "/saglik":   # sağlık paneli: yalnız burada, giriş arkasında (statik sayfalarda yok)
                gun = int(q.get("gun", 90)) if q.get("gun", "90").isdigit() else 90
                metin = saglik.sayfa(saglik.topla(gun=gun, sentetik_sart=s.require_synthetic))
                return self.send(200, kabuk.enjekte(metin, "saglik").encode(), "text/html; charset=utf-8",
                                 cache="private, no-store", csp=CSP_KABUK)
            if path == "/veri":     # veri haritası: sayı/tarih/kaynak adı + sağlık sayıları → yalnız gerçek modda
                if not app.gercek_acik():
                    return self.kapali()
                vp = Path(os.environ.get("CFV_SITE_VERI", VERI_VARSAYILAN))
                if not vp.is_file():
                    return self.send(404, "veri haritası henüz üretilmedi".encode())
                metin = kabuk.enjekte(vp.read_text(encoding="utf-8"), "kesif", css_ekle=False)
                return self.send(200, metin.encode(), "text/html; charset=utf-8", cache="private, no-store",
                                 csp=CSP_PANEL)    # her istekte diskten: yenileme anında görünür
            if path == "/api/meta":
                return self.json(s.meta())
            if path == "/api/density":
                return self.json(s.density(*self.range(q), q.get("step") if q.get("step") in ("day", "week", "month") else None))
            if path == "/api/window":
                return self.json(s.window(*self.range(q)))
            if path == "/api/lanes":       # nabız şeritleri: kova × (mesaj, foto, takvim, odak, video, yer)
                from cfv_site import seritler
                st = q.get("step") if q.get("step") in ("day", "week", "month") else "day"
                return self.json(seritler.lanes(s, *self.range(q), st, s.require_synthetic))
            if path == "/api/donemler":    # dönem bantları: [{ad, a, b, sira}] (albümler + düzeltme dosyası)
                from cfv_site import donemler
                return self.json({"donemler": donemler.donemler(s, s.require_synthetic)})
            if path == "/api/iz":          # iz şeridi: tek kişi/grup × kova sayısı (iğnelenen şerit)
                from cfv_site import seritler
                st = q.get("step") if q.get("step") in ("day", "week", "month") else "day"
                r = seritler.iz(s, q.get("tur", ""), q.get("id", "")[:20], *self.range(q), st)
                return self.json(r) if r else self.json({"error": "yok"}, 404)
            if path == "/api/saat":        # saat düzeyi (≤ 4 gün): şerit × dakika blokları
                from cfv_site import saat
                return self.json(saat.saat(s, *self.range(q), s.require_synthetic))
            if path == "/api/photos":
                return self.json(s.photos(*self.range(q)))
            if path == "/api/search":
                return self.json(s.search_people(q.get("q", "")[:80]))
            if path == "/api/kuyruk":        # kişi eşleştirme kuyruğu: yüz / Instagram / takma ad, etkiye göre
                from cfv_site import kuyruk
                return self.json(kuyruk.kartlar(s, q.get("tur", "hepsi")))
            if path.startswith("/api/kirpik/"):   # kırpık yüz: yalnız oturumla, önbelleğe alınmaz
                from cfv_site import kuyruk
                r = kuyruk.kirpik(s, path[len("/api/kirpik/"):])
                return self.send(200, r[0], r[1], cache="private, no-store") if r else self.send(404, b"yok")
            if path == "/api/matches":
                st = q.get("status", "pending")
                if st not in ("pending", "auto", "same", "different", "blocked", "all"):
                    raise ValueError
                return self.json(s.matches(st))
            m = re.fullmatch(r"/api/person/(\d+)", path)
            if m:
                p = s.person(int(m.group(1)))
                return self.json(p) if p else self.json({"error": "yok"}, 404)
            m = re.fullmatch(r"/api/event/(\d+)", path)
            if m:
                e = s.calendar_event(int(m.group(1)))
                return self.json(e) if e else self.json({"error": "yok"}, 404)
            m = re.fullmatch(r"/api/thumb/(\d+)", path)
            if m:
                return self.thumb(int(m.group(1)), int(q.get("s", 240)))
            return self.json({"error": "yok"}, 404)

        def static(self, name: str):
            if name not in STATIC_FILES:
                return self.send(404, b"yok")
            ct = STATIC_FILES[name]
            if ct.startswith("text/") or ct.endswith("+xml"):
                ct += "; charset=utf-8"
            # sürümlü vendor ve font değişmez; diğerleri her açılışta doğrulanır
            cache = "public, max-age=31536000, immutable" if name.startswith(("vendor/", "font/")) else "private, no-cache"
            return self.send(200, (STATIC / name).read_bytes(), ct, cache=cache)

        def kapali(self):
            sayfa_ = kabuk.sayfa("CFV", '<main class="sutun"><div class="sayfa-bas"><h1>Bu sayfa örnek veri modunda '
                                 'kapalı</h1><p>Gerçek veri gerektirir.</p></div></main>', "kesif")
            return self.send(200, sayfa_.encode(), "text/html; charset=utf-8", cache="private, no-store", csp=CSP_KABUK)

        def kokpit(self, path: str, q: dict, gm):
            """Bugün (/), geçmiş gün (/gun/<tarih>), /api/kokpit (ETag), /api/simdi. Sağlık alanı yok."""
            import datetime as _dt
            s = app.store
            sent = s.require_synthetic
            if not sent and not app.gercek_acik():
                raise NotSynthetic("şifre yok")
            simdi = simdi_al()
            if path == "/api/simdi":
                v = onbellek(("simdi", sent), 20, lambda: kokpit.simdi(simdi, sent))
                return self.json(v)
            gun = simdi.date()
            if gm:
                gun = _dt.date.fromisoformat(gm.group(1))
            elif q.get("g"):
                gun = _dt.date.fromisoformat(q["g"])
            if gun > simdi.date():
                return self.json({"error": "gelecek"}, 404) if path.startswith("/api/") else self.redirect("/")
            if gm and gun == simdi.date():
                return self.redirect("/")
            cn = None
            if gun == simdi.date():
                say = () if sent else tuple(kayit.durum(gun, False, simdi.timestamp())["sayilir"])
                cn = onbellek(("canli", sent, say), 50, lambda: ozet_veri.canli(simdi, sentetik=sent, sayilir=say))
            K = onbellek(("kokpit", sent, gun, simdi.strftime("%H%M")), 55,
                         lambda: kokpit.topla(simdi, sent, store=s, canli_d=cn, gun=gun))
            govde = json.dumps(kokpit.api(K), ensure_ascii=False, separators=(",", ":")).encode()
            etag = '"' + hashlib.sha1(govde).hexdigest()[:20] + '"'
            if path == "/api/kokpit":
                if self.headers.get("If-None-Match") == etag:
                    return self.send(304, b"", "application/json", headers={"ETag": etag})
                return self.send(200, govde, "application/json; charset=utf-8", headers={"ETag": etag})
            nonce = secrets.token_urlsafe(16)
            return self.send(200, kokpit.sayfa(K, nonce, etag).encode(), "text/html; charset=utf-8",
                             cache="private, no-store", csp=csp_kokpit(nonce))

        def veri_acik(self) -> bool:
            s = app.store
            if not s.require_synthetic and not app.gercek_acik():
                raise NotSynthetic("şifre yok")
            return s.require_synthetic

        def plan_sayfa(self, pm):
            """Yarını kur (/gun/yarin) ve bugünün planı (/plan/<bugün|yarın>)."""
            import datetime as _dt

            from cfv_site import yarin
            sent = self.veri_acik()
            simdi = simdi_al()
            g = simdi.date() + _dt.timedelta(days=1) if pm is None else _dt.date.fromisoformat(pm.group(1))
            if not (simdi.date() <= g <= simdi.date() + _dt.timedelta(days=1)):
                return self.redirect("/")
            nonce = secrets.token_urlsafe(16)
            return self.send(200, yarin.sayfa(g, sent, app.store, nonce, simdi.date()).encode(),
                             "text/html; charset=utf-8", cache="private, no-store", csp=csp_kokpit(nonce))

        def kabuk_sayfa(self, path: str):
            from cfv_site import hafta
            s = app.store
            sent = s.require_synthetic
            if path == "/kesif":
                from cfv_site import kesif
                simdi = simdi_al()
                ac = app.gercek_acik()
                K = onbellek(("kesif", sent, ac, simdi.date().isoformat()), 300,
                             lambda: kesif.topla(s, simdi.date(), sent, ac))
                return self.send(200, kesif.sayfa(K).encode(), "text/html; charset=utf-8",
                                 cache="private, no-store", csp=CSP_KABUK)
            if not sent and not app.gercek_acik():
                raise NotSynthetic("şifre yok")
            hm = HAFTA_YOL.match(path)
            et = hm.group(1) if hm else None
            simdi = simdi_al()
            try:
                W = onbellek(("hafta", sent, et, simdi.strftime("%Y%m%d%H%M")[:-1]), 120,
                             lambda: hafta.topla(simdi, sent, store=s, hafta=et))
            except ValueError:
                return self.redirect("/hafta")
            return self.send(200, hafta.sayfa(W).encode(), "text/html; charset=utf-8", cache="private, no-store",
                             csp=CSP_KABUK)

        def authed_post(self, path: str, d: dict):
            s = app.store
            if path == "/api/decision":
                a = (str(d["a"]["kind"]), str(d["a"]["alias"]))
                b = (str(d["b"]["kind"]), str(d["b"]["alias"]))
                if d["verdict"] not in ("same", "different"):
                    raise ValueError
                from cfv_site import kuyruk
                al = s.model().aliases
                if (a not in al or b not in al) and (a[0] in kuyruk.KUYRUK_KIND or b[0] in kuyruk.KUYRUK_KIND):
                    if not kuyruk.gecerli(s, a, b):
                        raise KeyError("aday yok")
                    return self.json({"id": s.decisions.add(a, b, d["verdict"], (d.get("note") or None))})
                return self.json({"id": s.decide(a, b, d["verdict"], (d.get("note") or None))})
            m = re.fullmatch(r"/api/decision/(\d+)/undo", path)
            if m:
                return self.json({"ok": s.decisions.undo(int(m.group(1)))})
            if path == "/api/link":
                return self.json({"id": s.link_people(int(d["a"]), int(d["b"]))})
            if path in ("/api/eylem", "/api/sessiz", "/api/plan", "/api/olay"):
                sent = self.veri_acik()
                simdi = simdi_al()
                if path == "/api/olay":
                    kayit.olcum(d, sent, ts=simdi.timestamp())
                    return self.send(204, b"")
                if path == "/api/plan":
                    import datetime as _dt

                    from cfv_site import yarin
                    r = yarin.kaydet(_dt.date.fromisoformat(str(d["g"])), list(d["bloklar"]), sent, simdi.date())
                else:
                    if path == "/api/sessiz":
                        d = {"tur": "sessiz", "dk": d.get("dk", 60)}
                    r = kokpit.eylem(d, simdi, sent, store=s)
                onbellek_sil(("kokpit", "canli", "simdi", "hafta"))
                return self.json(r)
            if path == "/api/ayarlar":
                return self.ayar_post(d)
            return self.json({"error": "yok"}, 404)

        def ayar_post(self, d: dict):
            """{"ayar": {k: v}} · {"varsayilan": [k, ...]} · {"hedef": olcu, "deger": x}. olay.jsonl'e yalnız anahtar adı."""
            from cfv_site import ayarlar, ayarlar_sayfa
            sent = self.veri_acik()
            simdi = simdi_al()
            ts = simdi.timestamp()
            if "hedef" in d:
                r = ayarlar.hedef_istek(str(d["hedef"]), d.get("deger"), ayarlar_sayfa.hedef_tanim(sent, simdi), sent, ts)
                kayit.olcum({"yol": "/ayarlar", "eylem": "ayar_hedef"}, sent, ts=ts)
                return self.json({"istek": r})
            if "varsayilan" in d:
                ks = d["varsayilan"] if isinstance(d["varsayilan"], list) else [d["varsayilan"]]
                if not ks or any(k not in ayarlar.SEMA for k in ks):
                    raise ValueError("anahtar")
                yeni = {k: ayarlar.VARSAYILAN[k] for k in ks}
            elif isinstance(d.get("ayar"), dict) and d["ayar"] and all(k in ayarlar.SEMA for k in d["ayar"]):
                yeni = d["ayar"]
            else:
                raise ValueError("ayar")
            A = ayarlar.yaz(yeni, sent, ts)
            for k in yeni:
                kayit.olcum({"yol": "/ayarlar", "eylem": ("ayar_" + k)[:24]}, sent, ts=ts)
            onbellek_sil(("kokpit", "canli", "simdi", "hafta", "ctx"))
            _, son_ts, _ = ayarlar.oku_ayrintili(sent)
            return self.json({"ayarlar": A, "varsayilan": ayarlar.VARSAYILAN,
                              "son": ayarlar_sayfa.son_metin(son_ts, simdi.tzinfo)})

        def range(self, q: dict) -> tuple[str, str]:
            d0, d1 = q.get("from", ""), q.get("to", "")
            if not (DATE.match(d0) and DATE.match(d1)) or d0 > d1:
                raise ValueError("tarih")
            return d0, d1

        # ---------------------------------------------------------- küçük resim
        def thumb(self, mid: int, size: int):
            size = min(THUMB_SIZES, key=lambda s: abs(s - size))
            info = app.store.media_path(mid)
            if not info:
                return self.send(404, b"yok")
            path, mime, day, uuid = info
            ready = ready_preview(uuid, size)
            if ready:
                return self.send(200, ready.read_bytes(), "image/jpeg", cache="private, max-age=604800")
            src = Path(path)
            if not src.is_file():
                return self.send(200, placeholder(mid, day, app.store.model().synthetic), "image/svg+xml",
                                 cache="private, max-age=86400")
            out = thumbs_dir() / f"{mid // 1000:04d}" / f"{mid}-{size}.jpg"
            if not out.is_file():
                with _thumb_sem:
                    if not out.is_file():
                        make_thumb(src, mime, out, size)
            if not out.is_file():
                return self.send(200, placeholder(mid, day, False), "image/svg+xml", cache="private, max-age=600")
            return self.send(200, out.read_bytes(), "image/jpeg", cache="private, max-age=604800")

    return H


UUID = re.compile(r"^[0-9A-Fa-f-]{8,64}$")


def ready_preview(uuid: str | None, size: int) -> Path | None:
    """Foto ajanının hazır önizlemeleri: photos/small (224 px) ve photos/thumbs (768 px)."""
    if not uuid or not UUID.match(uuid):
        return None
    base = db.data_dir() / "processed" / "photos"
    order = ("small", "thumbs") if size <= 240 else ("thumbs",)
    for sub in order:
        p = base / sub / f"{uuid}.jpg"
        if p.is_file():
            return p
    return None


def make_thumb(src: Path, mime: str, out: Path, size: int):
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.jpg")
    if mime.startswith("video/"):
        cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(src), "-frames:v", "1",
               "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease", str(tmp)]
    else:
        cmd = ["vipsthumbnail", str(src), "--size", f"{size}x{size}", "-o", f"{tmp}[Q=80,strip]"]
    try:
        subprocess.run(cmd, timeout=40, check=True, capture_output=True)
        os.replace(tmp, out)
    except (subprocess.SubprocessError, OSError):
        sys.stderr.write(f"thumb başarısız media={out.stem}\n")


def placeholder(mid: int, day: str, synthetic: bool) -> bytes:
    if synthetic:
        h = int(hashlib.md5(str(mid).encode()).hexdigest()[:6], 16)
        hue, hue2 = h % 360, (h // 360) % 360
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 180" width="240" height="180">'
                f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl({hue},45%,42%)"/>'
                f'<stop offset="1" stop-color="hsl({hue2},50%,28%)"/></linearGradient></defs>'
                f'<rect width="240" height="180" fill="url(#g)"/><circle cx="{60 + h % 120}" cy="70" r="26" fill="hsla(0,0%,100%,.18)"/>'
                f'<text x="12" y="166" font-family="sans-serif" font-size="14" fill="#fff" opacity=".85">'
                f'{html.escape(day or "")} · örnek</text></svg>').encode()
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 180" width="240" height="180">'
            '<rect width="240" height="180" fill="#2a2c33"/><text x="120" y="95" text-anchor="middle" '
            'font-family="sans-serif" font-size="13" fill="#888">dosya yok</text></svg>').encode()


_panel_onbellek: dict[str, tuple[float, str]] = {}
_onbellek: dict = {}
_onbellek_kilit = threading.Lock()


def onbellek(anahtar, sure: float, fn):
    """Küçük süreli önbellek (Özet verisi: activity.jsonl + zihin okuması pahalı). Eski girdiler budanır."""
    t = time.monotonic()
    with _onbellek_kilit:
        x = _onbellek.get(anahtar)
        if x and t - x[0] < sure:
            return x[1]
    v = fn()
    with _onbellek_kilit:
        _onbellek[anahtar] = (t, v)
        if len(_onbellek) > 200:
            for k in sorted(_onbellek, key=lambda k: _onbellek[k][0])[:100]:
                del _onbellek[k]
    return v


def onbellek_sil(on_ekler: tuple) -> None:
    """Kayıt değişti: o kayda bağlı önbellek girdileri (kokpit/canli/simdi) atılır, ilk yoklama yeni hâli görür."""
    with _onbellek_kilit:
        for k in [k for k in _onbellek if isinstance(k, tuple) and k and k[0] in on_ekler]:
            del _onbellek[k]


def panel_sayfa(ad: str) -> str:
    """Gelecek paneli sayfasını (gelecek/gidis) gerçek veriyle üret; 60 sn önbellek (activity.jsonl okuması pahalı)."""
    t = time.monotonic()
    if ad in _panel_onbellek and t - _panel_onbellek[ad][0] < 60:
        return _panel_onbellek[ad][1]
    import datetime as _dt

    from cfv.timeutil import DEFAULT_TZ
    from cfv_site import gelecek, gidis
    simdi = _dt.datetime.now(DEFAULT_TZ)
    if ad == "gelecek":
        gun = gelecek.son_tahmin_gunu(simdi.date())
        if gun is None:
            text = "<!doctype html><meta charset=utf-8><p>Dondurulmuş tahmin yok.</p>"
        else:
            text = gelecek.uret(gun, simdi if gun == simdi.date() else
                                _dt.datetime.combine(gun, _dt.time(23, 59), DEFAULT_TZ))
    else:
        text = gidis.sayfa(gidis.topla(simdi.date(), simdi))
    _panel_onbellek[ad] = (t, text)
    return text


def isit(app: App):
    """/api/meta'yı açılışta ısıt (zaman çizgisinin ilk açılışı soğuk model yüklemesini beklemesin)."""
    try:
        if app.store.require_synthetic or app.gercek_acik():
            app.store.meta()
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"ısıtma atlandı: {type(e).__name__}\n")


def serve(host: str, port: int):
    if host not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("cfv-site yalnız loopback dinler (dışa açma nginx ile, Tuna kararıyla).")
    app = App()
    if app.store.require_synthetic:
        try:
            app.store.model()
        except NotSynthetic:
            sys.exit(f"DB sentetik değil, açılmadı: {app.store.db_path} (CFV_SITE_REQUIRE_SYNTHETIC=1; "
                     "gerçek veri Tuna onayı ister)")
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=isit, args=(app,), daemon=True).start()
    if not app.store.require_synthetic:          # mola bildirimi (gerçek mod; şifre yoksa hiç hesaplamaz)
        from cfv_site import bildirim

        def _topla(simdi):
            say = tuple(kayit.durum(simdi.date(), False, simdi.timestamp())["sayilir"])
            cn = onbellek(("canli", False, say), 50, lambda: ozet_veri.canli(simdi, sentetik=False, sayilir=say))
            return onbellek(("kokpit", False, simdi.date(), simdi.strftime("%H%M")), 55,
                            lambda: kokpit.topla(simdi, False, store=app.store, canli_d=cn))
        bildirim.baslat(app.gercek_acik, _topla)
    if not app.auth.configured():
        sys.stderr.write("UYARI: şifre ayarlanmamış; site hiçbir veri dönmez. `src/site/cfv-site set-password`\n")
    if not app.store.require_synthetic:
        sys.stderr.write("GERÇEK VERİ modu: yalnız şifre dosyası varken açılır (Tuna kararı 2026-12-04)\n")
    sys.stderr.write(f"cfv-site http://{host}:{port}  db={app.store.db_path}\n")
    httpd.serve_forever()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cfv-site")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve")
    sp.add_argument("--host", default=os.environ.get("CFV_SITE_HOST", "127.0.0.1"))
    sp.add_argument("--port", type=int, default=int(os.environ.get("CFV_SITE_PORT", "3050")))
    sub.add_parser("set-password")
    a = ap.parse_args(argv)
    if a.cmd == "set-password":
        sys.exit(authmod.set_password_cli())

    serve(a.host, a.port)


if __name__ == "__main__":
    main()
