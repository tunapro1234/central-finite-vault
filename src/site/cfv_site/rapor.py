"""Başlık = grafik denetimi (PLAN §6 "Tutarlılık" [B], Faz 3).

Bir başlıktaki sayı ile altındaki grafikte çizilen sayı aynı alandan gelmeli. Bu modül, sayfanın SSR çıktısını
(HTML) ve ham sözlüğünü birlikte okuyup çelişkileri liste olarak döner. Testler boş liste bekler.
"""

from __future__ import annotations

import re

from cfv_site import bicim

NB = bicim.NB


def _sayi(s: str) -> int:
    return int(re.search(r"\d+", s).group())


def hafta(W: dict, html_: str) -> list[str]:
    hata: list[str] = []
    B = W["butce"]
    # 1) bütçe başlığı: "N kalem · M'si yolunda" ↔ satır sayısı ve yolunda noktaları
    m = re.search(r'id="butce-baslik">(\d+) kalem · (\d+|hiçbiri|bu hafta henüz veri yok)', html_)
    if not m:
        hata.append("bütçe başlığı yok")
    else:
        n, iyi = int(m.group(1)), (int(m.group(2)) if m.group(2).isdigit() else 0)
        satir = html_.count('class="b-satir')
        if n != satir:
            hata.append(f"bütçe başlığı {n} kalem, grafikte {satir} satır")
        if n > 5:
            hata.append("bütçe 5 satırı aşıyor")
        if iyi != html_.count('n-normalde'):
            hata.append(f"bütçe başlığı {iyi} yolunda, grafikte {html_.count('n-normalde')} dolu nokta")
    # 2) bullet dolgusu = satırdaki değer (data-t1) ve ölçeğe göre --s
    for s in B["satirlar"]:
        if s["deger"] is None:
            continue
        m = re.search(rf'data-kod="{s["kod"]}".*?--s:([\d.]+)" data-t0="[^"]*" data-t1="([^"]+)"', html_, re.S)
        if not m:
            hata.append(f"{s['kod']}: dolgu yok")
            continue
        if abs(float(m.group(2)) - s["deger"]) > 1e-6:
            hata.append(f"{s['kod']}: dolgu değeri {m.group(2)} ≠ {s['deger']}")
        if abs(float(m.group(1)) - min(1.0, s["deger"] / s["olcek"])) > 1e-3:
            hata.append(f"{s['kod']}: dolgu boyu ölçekle tutmuyor")
    # 3) yarım hafta: değer büyütülmez (ham toplam) — başlıktaki gün sayısı ile veri günü
    if W["acik"] and f"{W['gecen_gun']}/7 gün" not in html_:
        hata.append("yarım hafta gün sayısı yazmıyor")
    # 4) 7 gün başlığı toplamı = mini şeritlerdeki günlerin toplamı
    gun_top = sum(int(x) for x in re.findall(r'class="m-odak" data-t1="(\d+)"', html_))
    if bicim.sure(gun_top) not in W["gunler_baslik"]:
        hata.append(f"7 gün başlığı {W['gunler_baslik']} ≠ şeritler {bicim.sure(gun_top)}")
    # 5) uzun vade: başlıktaki "son 4 hafta" = koyu 4 noktanın ortalaması; iyi dönem çizgisi = etiket
    U = W.get("uzun")
    if U:
        nok = [float(x) for x in re.findall(r'class="u-son4"[^>]*data-t1="([\d.]+)"', html_)]
        if len(nok) != 4:
            hata.append(f"uzun vade: {len(nok)} koyu nokta (4 olmalı)")
        elif bicim.sure(sum(nok) / 4) not in U["cumle"]:
            hata.append(f"uzun vade başlığı {U['cumle']} ≠ noktalar {bicim.sure(sum(nok) / 4)}")
    # 6) deney: "M/N" = dolu nokta sayısı / ölçülen gün
    for blok in re.findall(r'<li class="deney">.*?</li>', html_, re.S):
        dolu = blok.count('class="d-tuttu"')
        olc = dolu + blok.count('class="d-tutmadi"')
        m = re.search(r'class="d-say">(\d+)/(\d+)<', blok)
        if m and (int(m.group(1)), int(m.group(2))) != (dolu, olc):
            hata.append(f"deney sayısı {m.group(0)} ≠ noktalar {dolu}/{olc}")
    return hata
