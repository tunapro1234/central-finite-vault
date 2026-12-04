"""TabPFN kalıntı gölgesi (deney2 B4_tabpfn_kalinti'nin canlı hâli): hedef = gerçek − son7, tahmin = taban + medyan.

    <deney2 venv>/bin/python tabpfn_golge.py <ozellikler.tsv> <uyku.tsv> <hedef YYYY-AA-GG> <cikti.json>

tahmin_dondur bunu TabPFN'in kurulu olduğu venv'de (CFV_TABPFN_PY, varsayılan /srv/cfv/tahmin/deney2/.venv) ayrı
süreç olarak koşar; süreç çıkınca GPU belleği bırakılır. Ayar yok (deney2'deki gibi): n_estimators=8, random_state=0.
Özellikler deney2 ortak2.ozellik() ile aynı 7 + hafta günü + taban:
  dun_sapma_<k> (= dun_<k> − son7_<k>), hafta_sonu, yer_okul, tkv_saat, son_kullanim, uyku_son7_sure, gece_pc_dk, dow, taban
uyku_son7_sure deney/veri.py ile aynı: hedef günden 2..8 gün önceki gecelerin (güven yüksek/orta) süre ortalaması.
Taban: son7 → dün → son gözlem (ortak2.yukle ve canlı birincil ile aynı geri düşüş).
Çıktı yalnız sayı: {hedef_h: {"nokta", "taban", "kalinti", "egitim_n"}, "cihaz", "sure_sn"}; uyku değeri yazılmaz.
Özellik hazırlığı yalnız stdlib (testler ana venv'de koşar); torch/tabpfn yalnız tahmin anında yüklenir.
"""
from __future__ import annotations

import json
import math
import sys
import time
from datetime import date, timedelta
from pathlib import Path

HEDEFLER = {"odak_dk": "odak", "net_aktif_dk": "aktif", "dagilma_payi": "dagilma"}
GUVENILIR = ("yüksek", "orta")


def _tsv(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()
    if not lines:
        return []
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def _f(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) else math.nan


def uyku_son7(uyku: list[dict], gun: str) -> float:
    """deney/veri.py: gece = akşamın tarihi; hedef d için d−2 … d−8 geceleri, güven yüksek/orta, süre_sa ortalaması."""
    U = {r.get("gece"): r for r in uyku}
    d = date.fromisoformat(gun)
    ss = []
    for k in range(2, 9):
        r = U.get((d - timedelta(days=k)).isoformat())
        if r and r.get("güven") in GUVENILIR and math.isfinite(_f(r.get("süre_sa"))):
            ss.append(_f(r["süre_sa"]))
    return sum(ss) / len(ss) if ss else math.nan


def hazirla(ozellik: list[dict], uyku: list[dict], hedef: str) -> dict:
    """ozellikler.tsv satırları (tarih sıralı) → hedef başına (X_egitim, y_kalinti, taban_egitim, x_hedef, taban_hedef).
    Eğitim: hedeften önceki, hedefi ve tabanı sonlu günler. Hedef günün satırı yoksa None döner."""
    satir = sorted((r for r in ozellik if r.get("tarih") and r["tarih"] <= hedef), key=lambda r: r["tarih"])
    if not satir or satir[-1]["tarih"] != hedef:
        return {}
    us7 = {r["tarih"]: uyku_son7(uyku, r["tarih"]) for r in satir}
    out = {}
    for h, k in HEDEFLER.items():
        y = [_f(r.get(h)) for r in satir]
        taban, son = [], math.nan
        for i, r in enumerate(satir):
            s7, dn = _f(r.get(f"son7_{k}")), _f(r.get(f"dun_{k}"))
            taban.append(s7 if math.isfinite(s7) else dn if math.isfinite(dn) else son)
            if math.isfinite(y[i]) and r["tarih"] < hedef:
                son = y[i]

        def x(r, L):
            return [_f(r.get(f"dun_{k}")) - _f(r.get(f"son7_{k}")), _f(r.get("hafta_sonu")), _f(r.get("yer_okul")),
                    _f(r.get("tkv_saat")), _f(r.get("son_kullanim")), us7[r["tarih"]], _f(r.get("gece_pc_dk")),
                    _f(r.get("dow")), L]

        tr = [i for i in range(len(satir) - 1) if math.isfinite(y[i]) and math.isfinite(taban[i])]
        out[h] = {"X": [x(satir[i], taban[i]) for i in tr], "r": [y[i] - taban[i] for i in tr],
                  "x": x(satir[-1], taban[-1]), "taban": taban[-1]}
    return out


def tahmin(H: dict) -> tuple[dict, str]:
    import numpy as np
    import torch
    from tabpfn import TabPFNRegressor

    torch.set_num_threads(2)
    cihaz = "cuda" if torch.cuda.is_available() else "cpu"
    out = {}
    try:
        for h, v in H.items():
            if not math.isfinite(v["taban"]) or len(v["r"]) < 10:
                out[h] = {"nokta": None, "taban": v["taban"], "kalinti": None, "egitim_n": len(v["r"])}
                continue
            m = TabPFNRegressor(device=cihaz, random_state=0, n_estimators=8)
            m.fit(np.array(v["X"], float), np.array(v["r"], float))
            p = float(m.predict(np.array([v["x"]], float), output_type="median")[0])
            out[h] = {"nokta": v["taban"] + p, "taban": v["taban"], "kalinti": p, "egitim_n": len(v["r"])}
    finally:
        if cihaz == "cuda":
            torch.cuda.empty_cache()
    return out, cihaz


def main(argv: list[str]) -> int:
    oz, uy, hedef, cikti = Path(argv[0]), Path(argv[1]), argv[2], Path(argv[3])
    t0 = time.time()
    H = hazirla(_tsv(oz), _tsv(uy), hedef)
    if not H:
        print(f"{hedef}: ozellikler.tsv'de hedef gün satırı yok", file=sys.stderr)
        return 3
    out, cihaz = tahmin(H)
    out = {"hedefler": out, "cihaz": cihaz, "sure_sn": round(time.time() - t0, 1),
           "model": "TabPFNRegressor(n_estimators=8, random_state=0), kalıntı (gerçek − taban), medyan"}
    cikti.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
