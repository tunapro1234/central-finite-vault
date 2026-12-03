"""Gece tahmin dondurma: bugünün (05:45'te koşar) verim tahminini üretip /srv/cfv/tahmin/donmus/<gün>.json'a yazar.

    python -m cfv_site.tahmin_dondur [--hedef 2026-12-05] [--donmus DIR] [--calisma DIR]

Sıra (hiçbir paylaşılan dosyanın üstüne yazılmaz; ara çıktılar --calisma dizinine gider):
  1. verim.py   (/srv/cfv/verim, ana venv)    OUT → <calisma>/verim     dünü kapatan gunluk-verim.tsv + saat-profili.tsv
  2. model.py   (/srv/cfv/tahmin, kendi venv) iki kez: ağırlıksız (<calisma>/tahmin-duz) ve zaman ağırlıklı
                (<calisma>/tahmin-agirlikli; sample_weight = 0.5 ** (gün_farkı / 21), Tuna isteği 2026-12-04).
                VERIM/PROFIL → 1. adımın çıktısı. Her hedef için CV MAE'si düşük olan koşunun tahmini seçilir.
  3. sonuc + panel ekleri → donmus/<gün>.json, O_EXCL ile (dosya varsa DOKUNMAZ), salt okunur (0400).
Panel ekleri, donmuş dosyayı kendi kendine yeter kılar: CV hataları, geçmiş günlerin odak toplamı, saat profili.
Bu gece için misafir bloğu varsayılmaz ("misafir_blok": null). Hedef günün yeri model.py'de EV varsayılır.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
SURUM = 2
YARI_OMUR = 21.0                     # gün; geçmişe azalan ağırlık (yarı ömür 3 hafta)
HEDEFLER = ("odak_dk", "net_aktif_dk", "dagilma_payi")
# betiği dosyasına dokunmadan yükleyip yamalayan koşucu (hedef venv'de çalışır)
KOSUCU = Path(__file__).with_name("model_kosucu.py")


def ortam(ad: str, varsayilan: str) -> Path:
    return Path(os.environ.get(ad, varsayilan))


def calistir(python: Path, betik: Path, yamalar: dict[str, Path], argv: list[str], zaman_asimi: int,
              yari_omur: float = 0.0) -> None:
    yam = json.dumps({k: str(v) for k, v in yamalar.items()})
    r = subprocess.run([str(python), str(KOSUCU), str(betik), yam, str(yari_omur), *argv],
                       capture_output=True, text=True, timeout=zaman_asimi)
    if r.stderr.strip():
        print(f"[{betik.name}] {r.stderr.strip()[-1500:]}", file=sys.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"{betik.name} çıkış kodu {r.returncode}")


def _tsv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    lines = p.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def ekler(tahmin: Path, verim: Path) -> dict:
    """Panelin gün boyunca kullandığı, dondurma anındaki yardımcı veriler (yalnız sayı)."""
    cv = [[r["tarih"], round(float(r["gercek"]), 1), round(float(r["model"]), 1)]
          for r in _tsv(tahmin / "cv-odak_dk.tsv")]
    gec = [[r["tarih"], round(float(r["odak_dk"]), 1)]
           for r in _tsv(tahmin / "ozellikler.tsv") if r.get("odak_dk") not in (None, "", "nan")]
    pro = [[r["yer"], int(r["saat"]), float(r["odak_dk_ort"])] for r in _tsv(verim / "saat-profili.tsv")]
    return {"cv_odak": cv, "gecmis_odak": gec, "saat_profili": pro}


def birlestir(duz: dict, agir: dict | None) -> tuple[dict, dict[str, str]]:
    """Her hedef için CV MAE'si (tüm CV günleri, model) düşük olan koşunun sonucunu al. Dönüş: (sonuç, seçim)."""
    d = json.loads(json.dumps(duz))
    secim = {h: "duz" for h in HEDEFLER}
    bilgi = {"yari_omur_gun": YARI_OMUR, "secim": secim, "mae": {}, "mae_son15": {}}
    for h in HEDEFLER:
        md = duz["hedefler"][h]["mae"]["model"]
        bilgi["mae"][h] = {"duz": md}
        bilgi["mae_son15"][h] = {"duz": duz["hedefler"][h]["mae_son15"]["model"]}
        if agir is None:
            continue
        ma = agir["hedefler"][h]["mae"]["model"]
        bilgi["mae"][h]["agirlikli"] = ma
        bilgi["mae_son15"][h]["agirlikli"] = agir["hedefler"][h]["mae_son15"]["model"]
        if ma < md:
            d["hedefler"][h] = agir["hedefler"][h]
            secim[h] = "agirlikli"
    d["agirlik"] = bilgi
    return d, secim


def dondur(d: dict, ek: dict, hedef: str, donmus: Path, simdi: dt.datetime) -> Path | None:
    """donmus/<hedef>.json'ı yalnız YOKSA yaz. Varsa None (üstüne yazma yok)."""
    d = json.loads(json.dumps(d))
    if d.get("hedef") != hedef:
        raise RuntimeError(f"sonuc.json hedefi {d.get('hedef')} != {hedef}")
    d["misafir_blok"] = None
    uyari = list(d.get("uyarilar") or [])
    if not (d.get("meta") or {}).get("takvim_etkinlik", 1):
        uyari.append("takvim okunamadı (takvim özellikleri boş)")
    if uyari:
        d["uyarilar"] = uyari
    d["dondurma"] = {"surum": SURUM, "zaman": simdi.isoformat(timespec="minutes"),
                     "kaynak": "cfv_site.tahmin_dondur", "yer_varsayim": "EV"}
    d["panel"] = ek
    donmus.mkdir(parents=True, exist_ok=True)
    hedef_p = donmus / f"{hedef}.json"
    veri = json.dumps(d, ensure_ascii=False, indent=1).encode()
    try:
        fd = os.open(hedef_p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    except FileExistsError:
        return None
    try:
        os.write(fd, veri)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        hedef_p.unlink(missing_ok=True)       # yarım dosya kalmasın (yalnız kendi az önce açtığımız)
        raise
    os.close(fd)
    return hedef_p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hedef", default=None, help="varsayılan: bugün (Europe/Istanbul)")
    ap.add_argument("--donmus", default=None)
    ap.add_argument("--calisma", default=None)
    a = ap.parse_args(argv)
    os.umask(0o077)                       # ara çıktılar da kişisel veri: yalnız root
    simdi = dt.datetime.now(TZ)
    hedef = a.hedef or simdi.date().isoformat()
    tahmin_kok = ortam("CFV_TAHMIN", "/srv/cfv/tahmin")
    verim_kok = ortam("CFV_VERIM", "/srv/cfv/verim")
    donmus = Path(a.donmus) if a.donmus else tahmin_kok / "donmus"
    calisma = Path(a.calisma) if a.calisma else ortam("CFV_DONDUR_CALISMA", "/srv/cfv/site/gece")

    if (donmus / f"{hedef}.json").exists():
        print(f"{hedef}: zaten dondurulmuş, dokunulmadı")
        return 0
    cv, ct, ca = calisma / "verim", calisma / "tahmin-duz", calisma / "tahmin-agirlikli"
    for p in (cv, ct, ca):
        if p.exists():
            shutil.rmtree(p)          # yalnız kendi çalışma dizinimiz
        p.mkdir(parents=True)
    for c in (".bp_status.json", ".bp_archive.json"):     # bp okunamazsa verim.py önbelleğe düşer
        if (verim_kok / c).exists():
            shutil.copy2(verim_kok / c, cv / c)

    calistir(ortam("CFV_VERIM_PY", "/srv/central-finite-vault/.venv/bin/python"), verim_kok / "verim.py",
             {"OUT": cv}, [], 900)
    tpy = ortam("CFV_TAHMIN_PY", str(tahmin_kok / ".venv/bin/python"))
    girdi = {"VERIM": cv / "gunluk-verim.tsv", "PROFIL": cv / "saat-profili.tsv"}
    calistir(tpy, tahmin_kok / "model.py", {"OUT": ct, **girdi}, ["--hedef", hedef], 1800)
    duz = json.loads((ct / "sonuc.json").read_text())
    try:
        calistir(tpy, tahmin_kok / "model.py", {"OUT": ca, **girdi}, ["--hedef", hedef], 1800, yari_omur=YARI_OMUR)
        agir = json.loads((ca / "sonuc.json").read_text())
    except Exception as ex:                # ağırlıklı koşu düşerse ağırlıksızla devam (uyarı JSON'da)
        print(f"ağırlıklı koşu başarısız: {ex}", file=sys.stderr)
        agir = None
    d, secim = birlestir(duz, agir)
    if agir is None:
        d.setdefault("uyarilar", []).append("ağırlıklı model koşmadı; yalnız ağırlıksız")
    p = dondur(d, ekler(ca if secim["odak_dk"] == "agirlikli" else ct, cv), hedef, donmus, simdi)
    if p is None:
        print(f"{hedef}: bu arada biri dondurmuş, dokunulmadı")
        return 0
    d = json.loads(p.read_text())
    h = d["hedefler"]
    for u in d.get("uyarilar", []):
        print(f"UYARI: {u}", file=sys.stderr)
    print(f"seçim: {secim} (yarı ömür {YARI_OMUR:.0f} gün)")
    print(f"{hedef}: donduruldu → {p} (odak {h['odak_dk']['nokta']:.0f} dk, aktif {h['net_aktif_dk']['nokta']:.0f} dk, "
          f"dağılma %{100 * h['dagilma_payi']['nokta']:.0f})")
    return 2 if d.get("uyarilar") else 0     # dosya yazıldı ama eksik girdiyle: servis "failed" görünsün


if __name__ == "__main__":
    raise SystemExit(main())
