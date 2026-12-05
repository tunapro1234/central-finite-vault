"""/ayarlar sayfası (sadelik RAPOR §4): tek sütun, 6 grup, anında kayıt. Dört kontrol türü: anahtar, parçalı seçici,
değer kutusu (−/+ adım), çip. Kutu yok; satır + ince çizgi (tablo.css dili). Sağlık değeri görünmez.

    sayfa(sentetik, simdi) → tam HTML (kabuk.sayfa, sekme "ayarlar": dişli etkin, hiçbir sekme etkin değil)
    hedef_tanim(sentetik, simdi) → sağlık dışı hedefler [{ad, olcu, hedef, yon}]
"""

from __future__ import annotations

import datetime as dt
import html
import json

from cfv_site import ayarlar, bicim, kabuk

ETIKET = {
    "rahat": "Rahat", "siki": "Sıkı",
    "dun": "Dün", "hafta": "Bu hafta", "model": "Model", "ders": "Ders hedefi",
    "her_gun": "Her gün", "pazartesi": "Pazartesi", "kapali": "Kapalı",
    "gelistirme": "Geliştirme", "agent": "Agent", "terminal": "Terminal", "cad-3d": "CAD", "belge": "Belge",
    "ai": "AI", "planlama": "Planlama", "iletisim": "İletişim", "toplanti": "Toplantı", "video": "Video",
}
# hakem ölçü türü → (JS biçim türü, adım çarpanı yok: değer doğal birimde gider)
HEDEF_TUR = {"sa": "sa", "pay": "pay", "gun": "gun", "dkgun": "dkgun", "adet": "adet"}


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def saat_metin(h: float) -> str:
    dk = int(round(h * 60))
    return f"{dk // 60:02d}:{dk % 60:02d}"


def _hedef_metin(tur: str, v: float) -> str:
    if tur == "pay":
        return f"%{round(v * 100)}"
    if tur == "sa":
        return f"{str(round(v, 1)).replace('.', ',') if v % 1 else int(v)} sa"
    if tur == "gun":
        return f"{int(v)} gün"
    if tur == "dkgun":
        return f"{int(v)} dk/gün"
    return f"{int(v)}"


def hedef_tanim(sentetik: bool, simdi: dt.datetime) -> list[dict]:
    from cfv_site import ozet
    if sentetik:
        return [{"ad": x["ad"], "olcu": x["olcu"], "hedef": x["hedef"], "yon": x["yon"]}
                for x in ozet.sentetik_topla(simdi)["hedefler"]]
    return [{"ad": h["ad"], "olcu": h["olcu"], "hedef": h["hedef"], "yon": h.get("yon", "artir")}
            for h in ozet.hedef_tanimlari()]


# ------------------------------------------------------------------------------------------- kontroller
def _secim(k: str, v) -> str:
    s = ayarlar.SEMA[k][1]
    return (f'<span class="secici" role="radiogroup" data-ayar="{k}" data-tur="secim">'
            + "".join(f'<button type="button" role="radio" data-v="{x}" aria-checked="{"true" if x == v else "false"}">'
                      f'{_e(ETIKET.get(x, x))}</button>' for x in s) + '</span>')


def _cipler(k: str, v: list, secenek: list[tuple[str, str]], en_cok: int | None = None) -> str:
    ek = f' data-en-cok="{en_cok}"' if en_cok else ""
    out = []
    for x, ad in secenek:
        sira = v.index(x) + 1 if x in v else 0
        no = f'<b class="sira">{sira}</b>' if en_cok and sira else ""
        out.append(f'<button type="button" class="cip-sec" data-v="{_e(x)}" aria-pressed="{"true" if sira else "false"}">'
                   f'{no}{_e(ad)}</button>')
    return f'<span class="cipler" data-ayar="{k}" data-tur="coklu"{ek}>{"".join(out)}</span>'


def _anahtar(k: str, v: bool, ad: str) -> str:
    return (f'<button type="button" class="anahtar" role="switch" data-ayar="{k}" data-tur="anahtar" '
            f'aria-checked="{"true" if v else "false"}" aria-label="{_e(ad)}"><i></i></button>')


def _kutu(k: str, v, tur: str | None = None, alt=None, ust=None, adim=None, metin: str | None = None,
          hedef: bool = False, ad: str = "") -> str:
    """Değer kutusu: − değer +. tur: saat | dk | sa | pay | gun | dkgun | adet."""
    if not hedef:
        tur_, (alt, ust, adim), _ = ayarlar.SEMA[k]
        tur = tur or tur_
        metin = saat_metin(v) if tur == "saat" else f"{v}" if tur == "adet" else f"{v} dk"
    veri = (f'data-hedef="{_e(k)}"' if hedef else f'data-ayar="{k}"')
    return (f'<span class="kutu" {veri} data-tur="{tur}" data-alt="{alt}" data-ust="{ust}" data-adim="{adim}" data-v="{v}">'
            f'<button type="button" class="adim" data-yon="-1" aria-label="{_e(ad)} azalt">−</button>'
            f'<output>{_e(metin)}</output>'
            f'<button type="button" class="adim" data-yon="1" aria-label="{_e(ad)} artır">+</button></span>')


def _satir(id_: str, ad: str, kontrol: str, A: dict, anahtarlar: tuple = (), alt: str = "", sinif: str = "") -> str:
    """anahtarlar: bu satırın 'varsayılan' düğmesinin döndürdüğü ayarlar (değer varsayılandan farklıysa görünür)."""
    vd = ""
    if anahtarlar:
        farkli = any(A[k] != ayarlar.VARSAYILAN[k] for k in anahtarlar)
        vd = (f'<button type="button" class="vars" data-varsayilan="{",".join(anahtarlar)}"'
              f'{"" if farkli else " hidden"}>varsayılan</button>')
    al = f'<small>{alt}</small>' if alt else ""
    return (f'<div class="ay-satir{sinif}" id="{id_}"><div class="ay-ad">{_e(ad)}{al}</div>'
            f'<div class="ay-kontrol">{kontrol}{vd}</div></div>')


def _grup(baslik: str, satirlar: list[str], not_: str = "") -> str:
    n = f'<p class="ay-not">{_e(not_)}</p>' if not_ else ""
    return f'<section class="ay-grup"><p class="etiket">{_e(baslik)}</p>{n}{"".join(satirlar)}</section>'


# ------------------------------------------------------------------------------------------- sayfa
def son_metin(ts: float | None, tz) -> str:
    if not ts:
        return "hepsi varsayılan, henüz değişiklik yok"
    t = dt.datetime.fromtimestamp(ts, tz)
    return f"son değişiklik: {bicim.tarih(t.date())} {t:%H:%M}"


def govde(sentetik: bool, simdi: dt.datetime) -> str:
    A, ts, bozuk = ayarlar.oku_ayrintili(sentetik)
    tanim = hedef_tanim(sentetik, simdi)
    bekleyen = ayarlar.bekleyen_istekler(sentetik)
    from cfv import hakem
    from cfv_site import ozet

    gorunum = [
        _satir("yogunluk", "Yoğunluk", _secim("yogunluk", A["yogunluk"]), A, ("yogunluk",)),
        _satir("bugun_satir", "Bugün'deki satırlar",
               _cipler("bugun_satir", A["bugun_satir"], [(x, ETIKET[x]) for x in ayarlar.SEMA["bugun_satir"][1]]),
               A, ("bugun_satir",), "Büyük sayı, öneri ve gün şeridi hep açık", " cok"),
        _satir("tahmin_oyunu", "Sabah tahmin oyunu", _secim("tahmin_oyunu", A["tahmin_oyunu"]), A, ("tahmin_oyunu",)),
        _satir("aksam_soru", "Akşam soruları", _anahtar("aksam_soru", A["aksam_soru"], "Akşam soruları"), A,
               ("aksam_soru",), "Gün kapanışındaki kısa evet/hayır soruları"),
        _satir("gunu_anlat", "Günü anlat", _anahtar("gunu_anlat", A["gunu_anlat"], "Günü anlat"), A,
               ("gunu_anlat",), "Akşamki düğme ve beş adımlık gün özeti"),
    ]
    if tanim:
        gorunum.append(_satir("hafta_hedef", "Hafta'da görünen hedefler",
                              _cipler("hafta_hedef", A["hafta_hedef"], [(h["olcu"], h["ad"]) for h in tanim], 5),
                              A, ("hafta_hedef",), "En çok 5, seçtiğin sırayla. Boşsa listedeki ilk 5.", " cok"))
    ritim = [
        _satir("gun_kapanis", "Gün kapanışı", _kutu("gun_kapanis", A["gun_kapanis"], ad="Gün kapanışı"), A,
               ("gun_kapanis",), "Sabah ekranı bu saatte başlar. Verinin gün sınırı değişmez."),
        _satir("ogle", "Öğle penceresi",
               _kutu("ogle_bas", A["ogle_bas"], ad="Öğle başı") + '<span class="ara">–</span>'
               + _kutu("ogle_bit", A["ogle_bit"], ad="Öğle sonu"), A, ("ogle_bas", "ogle_bit"),
               "Mola önerisi ve gün sonu tahmini bu aralığa bakar", " cift"),
        _satir("mola_hedef", "Mola hedefi", _kutu("mola_hedef", A["mola_hedef"], ad="Mola hedefi"), A, ("mola_hedef",)),
        _satir("plan_gecikme", "Plan hatırlatması", _kutu("plan_gecikme", A["plan_gecikme"], ad="Plan gecikmesi"), A,
               ("plan_gecikme",), "Plan bloğu başlayalı bu kadar geçti ve o iş hiç yapılmadıysa öneri çıkar"),
    ]
    odak = [_satir("odak_isler", "Odak sayılan işler",
                   _cipler("odak_isler", A["odak_isler"], [(x, ETIKET[x]) for x in ayarlar.SEMA["odak_isler"][1]]),
                   A, ("odak_isler",), "Bugünden sonrasına uygulanır; normal bandı 8 haftada yeni tanıma oturur", " cok"),
            _satir("daginik_esik", "Dağınıklık eşiği", _kutu("daginik_esik", A["daginik_esik"], ad="Dağınıklık eşiği"),
                   A, ("daginik_esik",), "Son 20 dakikanın bu kadarı dağınıksa öneri çıkar")]
    bild = [
        _satir("mola_bildirim", "Mola bildirimi", _anahtar("mola_bildirim", A["mola_bildirim"], "Mola bildirimi"), A,
               ("mola_bildirim",), "Laptopa sessiz bildirim"),
        _satir("mola_bildirim_dk", "Kaçıncı dakikada", _kutu("mola_bildirim_dk", A["mola_bildirim_dk"],
                                                              ad="Bildirim dakikası"), A, ("mola_bildirim_dk",),
               "Öğle molası bu kadar sürünce", "" if A["mola_bildirim"] else " kapali"),
        _satir("sessiz", "Sessiz saatler",
               _kutu("sessiz_bas", A["sessiz_bas"], ad="Sessiz başı") + '<span class="ara">–</span>'
               + _kutu("sessiz_bit", A["sessiz_bit"], ad="Sessiz sonu"), A, ("sessiz_bas", "sessiz_bit"),
               "Bu aralıkta bildirim gitmez", " cift"),
        _satir("bildirim_gunluk", "Günde en çok", _kutu("bildirim_gunluk", A["bildirim_gunluk"], ad="Günlük bildirim"),
               A, ("bildirim_gunluk",), "Bir günde gidebilecek bildirim sayısı", "" if A["mola_bildirim"] else " kapali"),
    ]
    hed = []
    for h in tanim:
        tur = hakem.OLCULER.get(h["olcu"], ("", "sa", False))[1]
        if tur not in HEDEF_TUR:
            continue
        alt, ust, adim = ayarlar.HEDEF_ARALIK[tur]
        b = bekleyen.get(h["olcu"])
        v = b["deger"] if b else h["hedef"]
        tavan = "tavan" if h.get("yon") in ozet.TAVANLI else "hedef"
        not_ = (f'yarın sabah {_hedef_metin(tur, v)} olur (şimdi {_hedef_metin(tur, h["hedef"])})' if b
                else f'haftalık {tavan}')
        hed.append(f'<div class="ay-satir" id="h-{_e(h["olcu"])}"><div class="ay-ad">{_e(h["ad"])}'
                   f'<small data-hedef-not data-simdi="{_e(_hedef_metin(tur, h["hedef"]))}">{_e(not_)}</small></div>'
                   f'<div class="ay-kontrol">{_kutu(h["olcu"], v, tur, alt, ust, adim, _hedef_metin(tur, v), True, h["ad"])}'
                   f'</div></div>')
    if not hed:
        hed = ['<p class="not">Hedef dosyası yok.</p>']
    veri = [
        _satir("saglik_sekme", "Sağlık sekmesi", _anahtar("saglik_sekme", A["saglik_sekme"], "Sağlık sekmesi"), A,
               ("saglik_sekme",), "Kapalıyken sayfa yine /saglik adresinde açılır"),
        '<form class="ay-satir ay-cikis" method="post" action="/logout"><div class="ay-ad">Oturum</div>'
        '<div class="ay-kontrol"><button type="submit" class="metin-dugme">Çıkış yap</button></div></form>',
    ]
    son = son_metin(ts, simdi.tzinfo)
    uyari = ('<p class="ay-uyari">Ayar dosyasının son satırı okunamadı; bir önceki geçerli sürüm kullanılıyor.</p>'
             if bozuk else "")
    return (f'<main class="sutun ayarlar"><h1>Ayarlar</h1>'
            f'<p class="ay-durum" id="ay-durum" aria-live="polite">Değişiklik anında kaydolur.</p>{uyari}'
            + _grup("Görünüm", gorunum) + _grup("Gün ritmi", ritim) + _grup("Odak", odak)
            + _grup("Bildirim", bild)
            + _grup("Hedefler", hed, "Değişiklik yarın sabah geçerli olur; Hafta ve hakem aynı hedefi görür.")
            + _grup("Veri ve oturum", veri)
            + f'<p class="ay-son" id="ay-son">{_e(son)}</p>'
            f'<script type="application/json" id="ay-vars">{json.dumps(ayarlar.VARSAYILAN).replace('<', chr(92) + 'u003c')}</script></main>')


def sayfa(sentetik: bool, simdi: dt.datetime) -> str:
    return kabuk.sayfa("Ayarlar · CFV", govde(sentetik, simdi), "ayarlar", css=("ayarlar.css",),
                       js=("ayarlar.js",), sentetik=sentetik)
