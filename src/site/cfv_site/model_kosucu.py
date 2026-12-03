"""Bir betiği (verim.py / model.py) dosyasına dokunmadan koşturur: modülü yükler, sabit yolları yamalar, main()'i çağırır.

    <venv>/bin/python model_kosucu.py <betik.py> '<{"OUT": "...", ...}>' <yari_omur_gun> [betik argümanları...]

yari_omur_gun > 0 ise model.py'nin her LightGBM fit'ine zaman ağırlığı eklenir: w = 0.5 ** (gün_farkı / yarı_ömür),
gün_farkı = o fit'in eğitim kümesindeki en yeni gün − satırın günü (en yeni gün ağırlığı 1). Satır → gün eşlemesi
model.py'nin kendi tablo() çıktısından alınır (egitim = odak_dk'si olan satırlar, sıra korunur).
Bu dosya tahmin venv'inde koşar (pandas/lightgbm oradan); cfv_site paketini import ETMEZ.
"""
import datetime as dt
import importlib.util
import json
import pathlib
import sys


def yukle(src: str):
    spec = importlib.util.spec_from_file_location("hedef_modul", src)
    m = importlib.util.module_from_spec(spec)
    sys.modules["hedef_modul"] = m
    spec.loader.exec_module(m)
    return m


def agirliklar(tarihler, yari_omur: float):
    gunler = [dt.date.fromisoformat(t) for t in tarihler]
    ref = max(gunler)
    return [0.5 ** ((ref - g).days / yari_omur) for g in gunler]


def agirlik_yamasi(m, yari_omur: float) -> None:
    durum = {"egitim_tarih": None}
    asil_tablo, asil_model = m.tablo, m.model

    def tablo(*a, **k):
        df, meta = asil_tablo(*a, **k)
        durum["egitim_tarih"] = [t for t, o in zip(df["tarih"], df["odak_dk"]) if o is not None and o == o]
        return df, meta

    def model(params=None, **kw):
        reg = asil_model(params, **kw)
        asil_fit = reg.fit

        def fit(X, y, *fa, **fk):
            if "sample_weight" not in fk and durum["egitim_tarih"] is not None:
                fk["sample_weight"] = agirliklar([durum["egitim_tarih"][i] for i in X.index], yari_omur)
            return asil_fit(X, y, *fa, **fk)

        reg.fit = fit
        return reg

    m.tablo, m.model = tablo, model


def main() -> int:
    src, yamalar, yari_omur, argv = sys.argv[1], json.loads(sys.argv[2]), float(sys.argv[3]), sys.argv[4:]
    m = yukle(src)
    for k, v in yamalar.items():
        setattr(m, k, pathlib.Path(v))
    if yari_omur > 0:
        agirlik_yamasi(m, yari_omur)
    sys.argv = [src] + argv
    return m.main()


if __name__ == "__main__":
    raise SystemExit(main())
