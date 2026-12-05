"""Keşif (sadelik RAPOR §3.5): 6 karo → 3 canlı satır, Bugün/Hafta ile aynı tablo dili.

    Arşiv          ilk yıl → bugün · aylık kapsam kıvılcımı · kayıt sayısı              → /zaman
    Kaynaklar      N kaynak · (durmuş) · M eşleşme bekliyor · kaynak noktaları         → /veri
    Model karnesi  bu ay Model X – Sen Y · günlük sonuç noktaları                        → /ayrinti/bugun-model-vs-ben.html

Gidiş (→ Hafta kıvılcımları) ve Eski Özet (?eski=1 adresi açık kalır) kalktı. /zaman motoruna dokunulmaz.
Kaynak sayıları cfv-main'in veri haritası dosyasından (aylik.json: kaynak → ay → adet) okunur, yalnız sayı;
"durmuş" yalnız cfv-main'in durum dosyası (durum.json: canli/durdu/tek) varsa yazılır, tahmin edilmez; dosya varken
noktayı o belirler, aylik'te olup durum'da olmayan kaynak (henüz veri gelmemiş) nokta olmaz. Sentetik kipte gerçek dosya okunmaz.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
from pathlib import Path

from cfv_site import bicim, kabuk

AYLIK_VARSAYILAN = "/srv/cfv/veri-haritasi/aylik.json"
DURUM_VARSAYILAN = "/srv/cfv/veri-haritasi/durum.json"
AY = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _ay_ekle(a: str, n: int) -> str:
    y, m = int(a[:4]), int(a[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


# ------------------------------------------------------------------------------------------- veri
def arsiv(store, bugun: dt.date) -> dict | None:
    """İlk gün, aylık kayıt toplamları (ilk aydan bu aya, boş ay 0), toplam kayıt, kişi sayısı."""
    m = store.meta()
    if not m.get("first"):
        return None
    D = store.density(m["first"], m["last"], "month")
    say = {b["d"][:7]: sum(v for k, v in b.items() if k != "d") for b in D["buckets"]}
    aylar, a = [], m["first"][:7]
    son = max(bugun.isoformat()[:7], m["last"][:7])
    while a <= son:
        aylar.append(say.get(a, 0))
        a = _ay_ekle(a, 1)
    return {"ilk": m["first"], "son": m["last"], "aylar": aylar, "toplam": sum(say.values()),
            "kisi": m.get("people", 0), "bekleyen": m.get("pending_matches", 0)}


def kaynaklar(bugun: dt.date) -> dict | None:
    """aylik.json → kaynak başına 'bu ay ya da geçen ay veri var mı'. Ad yazılmaz (sağlık kaynakları da sayılır)."""
    p = Path(os.environ.get("CFV_SITE_AYLIK", AYLIK_VARSAYILAN))
    try:
        A = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    bu = bugun.isoformat()[:7]
    gecen = _ay_ekle(bu, -1)
    durum = {}
    try:
        d = json.loads(Path(os.environ.get("CFV_SITE_KAYNAK_DURUM", DURUM_VARSAYILAN)).read_text(encoding="utf-8"))
        durum = d.get("kaynaklar", d) if isinstance(d, dict) else {}
    except (OSError, ValueError):
        durum = None
    noktalar = []
    for k, aylar in A.items():
        if not isinstance(aylar, dict) or not any(aylar.values()):
            continue
        if durum:   # durum dosyası karar verir: canli · durdu · tek (tek seferlik aktarım = gri); dosyada yoksa nokta yok
            if k not in durum:
                continue                                  # ör. hiç veri gelmemiş köprü: "bekliyor", gösterilmez
            noktalar.append({"canli": "canli", "durdu": "durdu"}.get(durum[k], "eski"))
        else:
            noktalar.append("canli" if (aylar.get(bu) or aylar.get(gecen)) else "eski")
    noktalar.sort(key=("canli", "eski", "durdu").index)
    return {"noktalar": noktalar, "sayi": len(noktalar), "canli": noktalar.count("canli"),
            "durmus": noktalar.count("durdu") if durum is not None else None}


def _kaynaklar_sentetik() -> dict:
    noktalar = ["canli"] * 9 + ["eski"] * 2 + ["durdu"]
    return {"noktalar": noktalar, "sayi": 12, "canli": 9, "durmus": 1}


def karne(bugun: dt.date, sentetik: bool) -> dict:
    """Bu ayın kapanmış günleri: (gün, sen, model, gerçek) → günlük sonuç + Model/Sen puanı (gunritmi.skor_hafta)."""
    from cfv_site import gunritmi, kokpit
    gecmis = kokpit._gecmis_sentetik(bugun) if sentetik else kokpit.gecmis_gunler(bugun)
    bas = bugun.replace(day=1)
    satir = kokpit._satirlar_aralik(bas, bugun, gecmis, sentetik)
    gunluk: dict[str, str] = {}
    for g, sen, model, gercek in satir:
        m, s = gunritmi.skor_hafta([(g, sen, model, gercek)])
        gunluk[g] = "sen" if s else ("model" if m else "esit")
    noktalar = [gunluk.get((bas + dt.timedelta(days=i)).isoformat(), "yok") for i in range((bugun - bas).days)]
    m, s = gunritmi.skor_hafta(satir)
    return {"ay": AY[bugun.month - 1], "model": m, "sen": s, "tahmin_gun": len(satir), "noktalar": noktalar}


def topla(store, bugun: dt.date, sentetik: bool, gercek_acik: bool) -> dict:
    if not sentetik and not gercek_acik:
        return {"sentetik": False, "kapali": True}
    return {"sentetik": sentetik, "kapali": False, "arsiv": arsiv(store, bugun),
            "kaynak": _kaynaklar_sentetik() if sentetik else kaynaklar(bugun), "karne": karne(bugun, sentetik)}


# ------------------------------------------------------------------------------------------- çizim
def kapsam(aylar: list[int]) -> str:
    """Aylık kayıt kıvılcımı: karekök ölçek (fotoğraf yığını küçük ayları ezmesin); boş ay çizgi altında boşluk."""
    if not aylar:
        return ""
    n, mx = len(aylar), math.sqrt(max(aylar) or 1)
    w = 2.0
    cub = "".join(f'<rect x="{i * w:.0f}" y="{22 - h:.1f}" width="{w - .6:.1f}" height="{h:.1f}"/>'
                  for i, v in enumerate(aylar) if v and (h := max(1.5, 22 * math.sqrt(v) / mx)))
    return (f'<svg class="m-kapsam" viewBox="0 0 {n * w:.0f} 22" preserveAspectRatio="none" aria-hidden="true">'
            f'<path class="k-taban" d="M0 21.75H{n * w:.0f}"/>{cub}</svg>')


def noktalar(liste: list[str], sinif: str) -> str:
    return f'<span class="m-nokta {sinif}">' + "".join(f'<i class="n-{x}"></i>' for x in liste) + '</span>'


def _bin(n: int) -> str:
    return f"{bicim.sayi(round(n / 1000))} bin" if n >= 10_000 else bicim.sayi(n)


def sayfa(K: dict) -> str:
    from cfv_site.kokpit import _t_satir
    sent = K["sentetik"]
    satir = []
    if K.get("kapali"):
        satir = [_t_satir("Arşiv", "zaman çizgisi", "", "", "", "/zaman"),
                 _t_satir("Kaynaklar", "veri haritası", "", "", "", "/veri"),
                 _t_satir("Model karnesi", "tahmin ve sen", "", "", "", "/ayrinti/bugun-model-vs-ben.html")]
    else:
        A, Q, M = K["arsiv"], K["kaynak"], K["karne"]
        if A:
            satir.append(_t_satir("Arşiv", f"{A['ilk'][:4]} → bugün", kapsam(A["aylar"]), _bin(A["toplam"]),
                                  f"kayıt · {bicim.sayi(A['kisi'])} kişi", "/zaman"))
        else:
            satir.append(_t_satir("Arşiv", "henüz kayıt yok", "", "—", "", "/zaman"))
        if Q:
            alt = f"{Q['sayi']} kaynak" + (f" · {Q['durmus']} durmuş" if Q.get("durmus") else "")
            satir.append(_t_satir("Kaynaklar", alt, noktalar(Q["noktalar"], "m-kaynak"), f"{Q['canli']} canlı",
                                  "bu ay ya da geçen ay veri geldi", "/veri"))
        else:
            satir.append(_t_satir("Kaynaklar", "veri haritası okunamadı", "", "—", "", "/veri"))
        if M["tahmin_gun"]:
            satir.append(_t_satir("Model karnesi", f"{M['ay']} · {M['tahmin_gun']} gün tahmin",
                                  noktalar(M["noktalar"], "m-karne"), f"Model {M['model']} – Sen {M['sen']}",
                                  "gerçeğe kim yakın", "/ayrinti/bugun-model-vs-ben.html"))
        else:
            satir.append(_t_satir("Model karnesi", f"{M['ay']} · henüz tahmin yok",
                                  noktalar(M["noktalar"], "m-karne"), "—", "sabah tahmini yap",
                                  "/ayrinti/bugun-model-vs-ben.html"))
    bekleyen = (K.get("arsiv") or {}).get("bekleyen") if not K.get("kapali") else 0
    es = (f'<p class="t-duzenle"><a href="/zaman#eslesmeler">{bicim.sayi(bekleyen)} eşleşmeyi karara bağla</a></p>'
          if bekleyen else "")
    not_ = ('<p class="not k-not">Örnek veri modunda Kaynaklar ve Model karnesi sayfaları kapalı.</p>' if sent else
            '<p class="not k-not">Sayılar için giriş şifresi gerekli.</p>' if K.get("kapali") else "")
    lej = ('<p class="k-lej"><i class="n-sen"></i>sen yakın <i class="n-model"></i>model yakın '
           '<i class="n-yok"></i>tahmin yok</p>') if not K.get("kapali") and K["karne"]["tahmin_gun"] else ""
    govde = (f'<main class="sutun kesif"><h1 class="h-baslik">Keşif</h1>'
             f'<section class="tablo k-tablo"><p class="etiket">Arşiv, kaynaklar ve model</p>{"".join(satir)}{es}'
             f'</section>{lej}{not_}</main>')
    return kabuk.sayfa("Keşif · CFV", govde, "kesif", css=("tablo.css", "kesif.css"), sentetik=sent)

