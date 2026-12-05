"""Ortak kabuk (PLAN §3, §7): <head>, üst çubuk (4 sekme), mobil alt çubuk, tarih gezinmesi, tazelik noktası.

    sayfa(baslik, govde, sekme, ...)   → tam HTML belgesi
    ust_cubuk(sekme, ...)              → yalnız çubuklar (başka sayfalara enjekte: /zaman, /veri, /ayrinti/*)
    enjekte(html_text, sekme)          → var olan bir HTML'e çubukları + tokens/temel.css'i ekler, meta refresh'i söker

Sekmeler: Bugün / · Hafta /hafta · Keşif /kesif · Sağlık /saglik. Renk yok (tokens.css'te).
"""

from __future__ import annotations

import datetime as dt
import html
import re

from cfv_site import bicim

SEKMELER = (("bugun", "Bugün", "/"), ("hafta", "Hafta", "/hafta"), ("kesif", "Keşif", "/kesif"),
            ("saglik", "Sağlık", "/saglik"))
IKON = {
    "bugun": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3" class="dolu"/>',
    "hafta": '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 10h16M8 14h3M13 14h3"/>',
    "kesif": '<path d="M12 3.5l8.5 8.5-8.5 8.5-8.5-8.5z"/><circle cx="12" cy="12" r="2"/>',
    "saglik": '<path d="M12 19.5s-7-4.3-7-9.5a4 4 0 017-2.6A4 4 0 0119 10c0 5.2-7 9.5-7 9.5z"/>',
}
SOL = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3L5 8l5 5"/></svg>'
SAG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg>'
LOGO = ('<svg class="logo" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" class="logo-iz"/>'
        '<path d="M12 3.5a8.5 8.5 0 1 1-8.1 11" class="logo-dolu"/></svg>')
BAS_OGELER = re.compile(r"(\s*<!doctype[^>]*>)?(\s*(<html[^>]*>|<head[^>]*>|<meta[^>]*>|<title>.*?</title>|<link[^>]*>|"
                        r"<style[^>]*>.*?</style>))*", re.I | re.S)
META_REFRESH = re.compile(r"<meta[^>]+http-equiv=[\"']?refresh[^>]*>", re.I)


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def head(baslik: str, css: tuple = (), nonce: str | None = None) -> str:
    ek = "".join(f'<link rel="stylesheet" href="/static/{_e(c)}">' for c in css)
    return (f'<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            f'<meta name="robots" content="noindex,nofollow"><meta name="color-scheme" content="light">'
            f'<title>{_e(baslik)}</title>'
            f'<link rel="preload" href="/static/font/hanken-grotesk-latin.woff2" as="font" type="font/woff2" crossorigin>'
            f'<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">'
            f'<link rel="stylesheet" href="/static/tokens.css"><link rel="stylesheet" href="/static/temel.css">{ek}')


def _tarih_nav(gun: str | None, bugun_mu: bool, menu: str = "") -> str:
    if not gun:
        return ""
    g = dt.date.fromisoformat(gun)
    once = (g - dt.timedelta(days=1)).isoformat()
    sonra = g + dt.timedelta(days=1)
    bugun = dt.date.today()
    sag = (f'<a class="ok-dugme" href="{"/" if sonra >= bugun else "/gun/" + sonra.isoformat()}" aria-label="Sonraki gün" '
           f'data-kisayol="sonraki">{SAG}</a>' if not bugun_mu else f'<span class="ok-dugme pasif" aria-hidden="true">{SAG}</span>')
    return (f'<nav class="tarih-nav" aria-label="Gün"><a class="ok-dugme" href="/gun/{once}" aria-label="Önceki gün" '
            f'data-kisayol="onceki">{SOL}</a>{_tarih(g, menu)}{sag}</nav>')


def _tarih(g: dt.date, menu: str) -> str:
    """Tarih; menü varsa dokununca açılır (1 sa sessiz · günü askıya al · nasıl okunur)."""
    if not menu:
        return f'<span class="tarih">{_e(bicim.tarih(g))}</span>'
    return (f'<details class="tarih-menu"><summary class="tarih" aria-label="{_e(bicim.tarih(g))} · gün menüsü">'
            f'{_e(bicim.tarih(g))}<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg></summary>'
            f'<div class="menu" role="menu">{menu}</div></details>')


DISLI = ('<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 2.8v2.4M12 18.8v2.4'
         'M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M5.5 18.5l1.7-1.7M16.8 7.2l1.7-1.7"/>'
         '<circle cx="12" cy="12" r="6.2"/></svg>')


def _sekmeler(sekme: str, sentetik: bool) -> tuple:
    """Ayarlar'da Sağlık sekmesi kapatılabilir (sayfa yine açılır; o sayfadayken sekme görünür)."""
    from cfv_site import ayarlar
    if ayarlar.oku(sentetik)["saglik_sekme"] or sekme == "saglik":
        return SEKMELER
    return tuple(x for x in SEKMELER if x[0] != "saglik")


def ust_cubuk(sekme: str, gun: str | None = None, bugun_mu: bool = True, tazelik: str | None = None,
              taze: bool = False, sentetik: bool = False, menu: str = "") -> str:
    SEK = _sekmeler(sekme, sentetik)
    sek = "".join(f'<a href="{h}" class="sekme{" etkin" if k == sekme else ""}"'
                  f'{" aria-current=page" if k == sekme else ""} data-kisayol="{i + 1}">{_e(ad)}</a>'
                  for i, (k, ad, h) in enumerate(SEK))
    alt = "".join(f'<a href="{h}" class="alt-sekme{" etkin" if k == sekme else ""}"'
                  f'{" aria-current=page" if k == sekme else ""}><svg viewBox="0 0 24 24" aria-hidden="true">{IKON[k]}</svg>'
                  f'<span>{_e(ad)}</span></a>' for k, ad, h in SEK)
    taz = (f'<span class="tazelik{" taze" if taze else ""}" id="tazelik"><i class="t-nokta"></i>'
           f'<span class="t-ad">veri</span> <b id="tazelik-saat">{_e(tazelik)}</b></span>' if tazelik else "")
    orn = '<span class="cip orn">Örnek veri</span>' if sentetik else ""
    return (f'<header class="ust-cubuk"><div class="ust-ic"><a class="marka" href="/" aria-label="CFV, Bugün">{LOGO}'
            f'<span>CFV</span></a><nav class="sekmeler" aria-label="Bölümler">{sek}</nav><div class="ust-sag">{orn}'
            f'{_tarih_nav(gun, bugun_mu, menu)}{taz}<a class="disli{" etkin" if sekme == "ayarlar" else ""}" '
            f'href="/ayarlar" aria-label="Ayarlar"{" aria-current=page" if sekme == "ayarlar" else ""}>{DISLI}</a>'
            f'</div></div></header>'
            f'<nav class="alt-cubuk" aria-label="Bölümler">{alt}</nav>')


def sayfa(baslik: str, govde: str, sekme: str, gun: str | None = None, bugun_mu: bool = True,
          tazelik: str | None = None, taze: bool = False, css: tuple = (), js: tuple = (),
          nonce: str | None = None, sentetik: bool = False, sinif: str = "", menu: str = "") -> str:
    scr = "".join(f'<script type="module" src="/static/{_e(j)}"></script>' for j in js)
    nn = f' data-nonce="{_e(nonce)}"' if nonce else ""
    from cfv_site import ayarlar
    if ayarlar.oku(sentetik)["yogunluk"] == "siki":
        sinif = (sinif + " siki").strip()
    return (f'<!doctype html><html lang="tr"><head>{head(baslik, css, nonce)}{scr}</head>'
            f'<body class="{_e(sinif)}"{nn}>{ust_cubuk(sekme, gun, bugun_mu, tazelik, taze, sentetik, menu)}{govde}</body></html>')


def enjekte(metin: str, sekme: str = "kesif", css_ekle: bool = True) -> str:
    """Var olan bir HTML'e kabuk çubuklarını ekler; meta refresh'i söker. Sayfanın kendi CSS'i korunur;
    tokens+temel.css yalnız <link> kabul eden (CSP_APP) sayfalara eklenir. Tek dosya panel sayfaları
    (CSP_PANEL: dış stil yok) için css_ekle=False + satır içi kabuk stili kullanılır."""
    metin = META_REFRESH.sub("", metin)
    if css_ekle:
        ek = ('<link rel="stylesheet" href="/static/tokens.css"><link rel="stylesheet" href="/static/temel.css">')
    else:
        ek = f"<style>{satir_ici_css()}</style>"
    cub = ust_cubuk(sekme)
    if "</head>" in metin:
        metin = metin.replace("</head>", ek + "</head>", 1)
        m = re.search(r"<body[^>]*>", metin, re.I)
        if m:
            return metin[:m.end()] + cub + metin[m.end():]
    # <head>/<body>'siz kısa belge: doctype + baştaki head öğelerinden sonra (quirks moduna düşmesin)
    m = BAS_OGELER.match(metin)
    i = m.end() if m else 0
    return metin[:i] + ek + cub + metin[i:]


_SATIR_ICI: str | None = None


def satir_ici_css() -> str:
    """Panel sayfaları (CSP_PANEL: style-src 'unsafe-inline', font-src data:) için kabuk stili: tokens + temel'in
    çubuk bölümü, font gömülü değil (sistem yazı tipine düşer; sayfanın kendi gömülü fontu varsa o kullanılır)."""
    global _SATIR_ICI
    if _SATIR_ICI is None:
        from pathlib import Path
        st = Path(__file__).parent / "static"
        tok = (st / "tokens.css").read_text(encoding="utf-8")
        tok = re.sub(r"@font-face\{[^}]*\}", "", tok)
        tem = (st / "temel.css").read_text(encoding="utf-8")
        i = tem.find("/*KABUK-BAS*/")
        j = tem.find("/*KABUK-SON*/")
        _SATIR_ICI = tok + (tem[i:j] if i >= 0 and j > i else "")
    return _SATIR_ICI
