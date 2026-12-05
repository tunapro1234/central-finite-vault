"""/zaman dönem bantları (RAPOR §3.5): üstte iki sıra, okul yılı gibi uzun dönemler (sıra 0) ve gezi/sezon gibi kısa
dönemler (sıra 1). Tıklayınca o döneme inilir.

Kaynak (gerçek kip):
  1. processed/instagram-v4/_yapi.json: Tuna'nın y-* albümleri. Albümün fotoğraf tarihlerinin ortadaki %80'i
     ≤ 400 günse dönem sayılır (konu albümleri yıllara yayılır, onlar elenir). Başlık albümün kendi başlığıdır.
  2. Düzeltme dosyası (isteğe bağlı) /var/lib/cfv-site/donemler.json (CFV_SITE_DONEMLER):
       {"ekle": [{"ad": "...", "a": "YYYY-MM-DD", "b": "YYYY-MM-DD", "sira": 0}],
        "gizle": ["y-albüm-anahtarı", ...], "ad": {"y-albüm-anahtarı": "Görünen ad"}}
Sağlık sözcüğü geçen başlık gösterilmez. Sentetik kipte uydurma dönemler döner (repo herkese açık).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

EN_UZUN_GUN = 400          # albümün çekirdek aralığı bundan uzunsa dönem değil, konu albümü
UZUN_DONEM_GUN = 120       # bundan uzun dönem üst sıraya (okul yılı gibi)
_TARIH = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_onb: dict = {}


def duzeltme_yolu() -> Path:
    return Path(os.environ.get("CFV_SITE_DONEMLER", "/var/lib/cfv-site/donemler.json"))


def _imza(*yollar: Path) -> tuple:
    out = []
    for p in yollar:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


def albumlerden(yapi: dict) -> list[dict]:
    """_yapi.json → [{anahtar, ad, a, b}] (yalnız dönem gibi duran albümler; ortadaki %80 aralık)."""
    out = []
    for k, v in (yapi or {}).items():
        if not isinstance(v, dict) or not k.startswith("y-"):
            continue
        ds = sorted(str(t)[:10] for t in (v.get("tarih") or {}).values() if t and _TARIH.match(str(t)[:10]))
        if len(ds) < 5:
            continue
        n = len(ds)
        a, b = ds[int(n * 0.1)], ds[min(n - 1, int(n * 0.9))]
        if (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days > EN_UZUN_GUN:
            continue
        out.append({"anahtar": k, "ad": str(v.get("baslik") or k[2:]), "a": a, "b": b})
    return out


def _sirala(D: list[dict]) -> list[dict]:
    """Sıra: verilmişse o; yoksa uzunluğa göre. Aynı sırada çakışan kısa dönem öbür sıraya geçer (yer varsa)."""
    D = sorted(D, key=lambda p: (p["a"], p["b"]))
    for p in D:
        if p.get("sira") not in (0, 1):
            p["sira"] = 0 if (dt.date.fromisoformat(p["b"]) - dt.date.fromisoformat(p["a"])).days >= UZUN_DONEM_GUN else 1
    son = {0: "", 1: ""}
    for p in D:
        s = p["sira"]
        if p["a"] <= son[s] and p["a"] > son[1 - s]:
            p["sira"] = s = 1 - s
        son[s] = max(son[s], p["b"])
    return D


def sentetik(ilk: str, son: str) -> list[dict]:
    """Örnek veri: okul yılları (Eylül–Haziran) + her yaz kısa bir gezi. Gerçek kayıt yok."""
    a, b = dt.date.fromisoformat(ilk).year, dt.date.fromisoformat(son).year
    out = []
    for y in range(a, b + 1):
        out.append({"ad": f"{y}–{y + 1} okul yılı", "a": f"{y}-09-15", "b": f"{y + 1}-06-12", "sira": 0})
        out.append({"ad": "Yaz gezisi", "a": f"{y}-07-08", "b": f"{y}-07-19", "sira": 1})
        if y % 2 == 0:
            out.append({"ad": "Robotik sezonu", "a": f"{y}-01-07", "b": f"{y}-04-20", "sira": 1})
    return [p for p in out if p["b"] >= ilk and p["a"] <= son]


def donemler(store, sentetik_mi: bool) -> list[dict]:
    from cfv import db
    from cfv_site.data import saglik_basligi
    m = store.meta()
    if sentetik_mi:
        return _sirala(sentetik(m["first"] or "2020-01-01", m["last"] or "2020-12-31"))
    yapi_yol = db.data_dir() / "processed" / "instagram-v4" / "_yapi.json"
    imza = _imza(yapi_yol, duzeltme_yolu())
    if _onb.get("imza") == imza:
        return _onb["veri"]
    try:
        yapi = json.loads(yapi_yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        yapi = {}
    try:
        duz = json.loads(duzeltme_yolu().read_text(encoding="utf-8"))
        if not isinstance(duz, dict):
            duz = {}
    except (OSError, ValueError):
        duz = {}
    gizle, adlar = set(duz.get("gizle") or []), duz.get("ad") or {}
    D = []
    for p in albumlerden(yapi):
        if p["anahtar"] in gizle:
            continue
        D.append({"ad": str(adlar.get(p["anahtar"], p["ad"])), "a": p["a"], "b": p["b"]})
    for p in duz.get("ekle") or []:
        if isinstance(p, dict) and _TARIH.match(str(p.get("a", ""))) and _TARIH.match(str(p.get("b", ""))) and p.get("ad"):
            D.append({"ad": str(p["ad"]), "a": p["a"], "b": max(p["a"], p["b"]),
                      **({"sira": p["sira"]} if p.get("sira") in (0, 1) else {})})
    D = _sirala([{**p, "ad": p["ad"][:40]} for p in D if not saglik_basligi(p["ad"])])
    _onb.update(imza=imza, veri=D)
    return D
