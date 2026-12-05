"""Hafta (/hafta) ve Keşif (/kesif) — Faz 1 kabuğu.

Hafta şimdilik eski Özet'in Hedefler ve Günler bölümlerini yeni kabukta gösterir (PLAN §8 Faz 1 madde 2);
bütçe/deney/hakem Faz 3'te. Keşif giriş karoları: çıkışsız sayfa kalmaz. Sağlık verisi yok.
"""

from __future__ import annotations

import html

from cfv_site import kabuk, ozet


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def sayfa(ctx: dict) -> str:
    normal = ozet.normal_gun(ctx)
    hd = ctx["hedefler"]
    gor, diger = hd[:ozet.GORUNEN_HEDEF], hd[ozet.GORUNEN_HEDEF:]
    bg = ctx["bugun"]
    hg = ozet.hafta_gunleri(bg)
    bu_h = [ctx["gunler"][g.isoformat()]["odak"] for g in hg if g < bg and g.isoformat() in ctx["gunler"]]
    gun_bas = (f"Bu hafta PC günlerinde ortalama {ozet.sa_dk(sum(bu_h) / len(bu_h))} odak"
               + (f"; normal gün {ozet.sa_dk(normal)}." if normal else ".")) if bu_h else (
        f"Normal gün {ozet.sa_dk(normal)} odak." if normal else "Günlük odak.")
    kisim = "kısmi hafta, " if bg.weekday() < 6 else ""
    diger_html = ""
    if diger:
        diger_html = (f'<details class="diger"><summary>Diğer hedefler ({len(diger)})</summary>'
                      f'<div class="kutu">{ozet.iki(ozet.svg_hedefler, diger)}</div></details>')
    hn = bg.isocalendar()
    govde = (f'<main class="sutun hafta"><div class="sayfa-bas"><p class="etiket">Hafta {hn[1]} · {_e(kisim)}'
             f'{ctx["hedef_gun"]} günlük veri</p><h1>{_e(ozet.baslik_hedef(hd))}</h1></div>'
             f'<section class="bolum-ilk"><p class="etiket">Hedefler</p>'
             f'<p class="not">Saatler haftalık eşdeğer. Gri çentik taban (önceki 4 hafta), koyu çentik hedef.</p>'
             f'<div class="kutu">{ozet.iki(ozet.svg_hedefler, gor) if gor else "<p class=not>Hedef yok.</p>"}</div>'
             f'{diger_html}</section>'
             f'<section class="bolum"><p class="etiket">Günler</p><h2>{_e(gun_bas)}</h2>'
             f'<p class="not">Her çubuk bir günün PC odağı. Kesik çizgi normal gün.</p>'
             f'<div class="kutu">{ozet.iki(ozet.svg_bugun, ctx, normal)}</div></section>'
             f'<footer class="alt-not-sade"><a href="/?eski=1">Eski Özet</a> · 3 hafta açık kalır'
             f'{" · <span class=cip>Örnek veri</span>" if ctx.get("sentetik") else ""}</footer></main>')
    return kabuk.sayfa("Hafta · CFV", govde, "hafta", css=("ozet.css", "hafta.css"), sentetik=ctx.get("sentetik", False))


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
