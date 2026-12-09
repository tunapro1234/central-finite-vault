"""Kişi eşleştirme inceleme kuyruğu: yüz kümesi, Instagram hesabı ve takma ad çifti tek listede, etkiye göre.

Kaynak (sözleşme /srv/cfv/arayuz/KIMLIK-KUYRUK.md):
  - CFV_KIMLIK (cfv-kimlik'in kimlik.sqlite'ı, salt okunur) varsa `aday` tablosu (yuz/instagram);
  - örnek veri modunda sentetik kümeler/hesaplar (repo herkese açık: gerçek ad, yüz, hesap yok);
  - takma ad çiftleri her zaman mevcut eşleşme modelinden (Store.matches).
Kararlar şimdilik decisions.sqlite'a (kind, alias) anahtarıyla yazılır: yüz → ('yuz', küme), Instagram →
('instagram', kullanıcı). cfv-kimlik göçü bitince aynı çağrı kimlik.sqlite'a yönlenir.
Yüz/rehber/Instagram verisi yalnız oturumlu /zaman eşleşmeler sekmesinde; Bugün, gidis, gizli link yok.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path

from cfv_site.decisions import ordered

TURLER = ("yuz", "instagram", "alias")
KUYRUK_KIND = ("yuz", "instagram")
KIRPIK_YOL = re.compile(r"[A-Za-z0-9_-]{1,40}/\d{1,3}\.jpg")
SON_KARAR = 8


def kimlik_yolu() -> Path | None:
    p = os.environ.get("CFV_KIMLIK")
    return Path(p) if p else None


def kirpik_kok() -> Path | None:
    p = os.environ.get("CFV_KIRPIK")
    return Path(p) if p else None


def _kimlik_adaylar(p: Path) -> list[dict]:
    """kimlik.sqlite aday tablosu (yuz/instagram). Tablo/dosya yoksa boş."""
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True) as c:
            rows = c.execute("SELECT id, tur, a_kind, a_alias, b_kind, b_alias, etki, guven, yontem, ozet FROM aday "
                             "WHERE tur IN ('yuz','instagram')").fetchall()
    except sqlite3.Error:
        return []
    out = []
    for i, tur, ak, aa, bk, ba, etki, guven, yontem, oz in rows:
        try:
            o = json.loads(oz) if oz else {}
        except ValueError:
            o = {}
        out.append({"id": f"k{i}", "tur": tur, "a": (ak, aa), "b": (bk, ba), "etki": int(etki or 0),
                    "guven": float(guven or 0), "yontem": yontem or "", "ozet": o if isinstance(o, dict) else {}})
    return out


def sentetik_adaylar(m) -> list[dict]:
    """Örnek veri: en çok kaydı olan kişilerden yüz kümeleri ve Instagram hesapları (belirlenimci)."""
    kisiler = sorted(m.members, key=lambda cid: (-sum(n for *_, n in m.pday.get(cid, [])), cid))[:14]
    out = []
    for i, cid in enumerate(kisiler):
        ad = m.name[cid]
        a = m.members[cid][0]
        rows = m.pday.get(cid, [])
        top = sum(n for *_, n in rows)
        ilk, son = (rows[0][0][:7], rows[-1][0][:7]) if rows else (None, None)
        if i % 3 != 2:
            k = f"S{i + 1:03d}"
            n = 4 + (i * 7) % 40
            out.append({"id": f"s{i}", "tur": "yuz", "a": a, "b": ("yuz", k), "etki": top + n, "guven": 0.55 + (i % 4) / 10,
                        "yontem": "takvim+wa", "ozet": {"kume": k, "yuz_sayisi": n, "ilk_ay": ilk, "son_ay": son,
                                                        "aday_ad": ad, "kirpik": [f"{k}/{j}.jpg" for j in range(1, 1 + min(6, n))]}})
        else:
            u = re.sub(r"[^a-z0-9]", "", ad.lower().replace("ı", "i").replace("ö", "o").replace("ü", "u")
                       .replace("ş", "s").replace("ç", "c").replace("ğ", "g"))[:14] or f"hesap{i}"
            out.append({"id": f"s{i}", "tur": "instagram", "a": a, "b": ("instagram", u), "etki": top // 2 + 3,
                        "guven": 0.6, "yontem": "ad+rehber", "ozet": {"kullanici": u, "gorunen_ad": ad, "dm": 3 + i * 5,
                                                                    "ilk_ay": ilk, "son_ay": son, "avatar": None}})
    return out


def adaylar(store) -> list[dict]:
    p = kimlik_yolu()
    if p is not None and p.exists():
        return _kimlik_adaylar(p)
    if store.require_synthetic:
        return sentetik_adaylar(store.model())
    return []


def _taraf(store, m, k) -> dict:
    if k in m.aliases:
        cid = m.canon_of_key[k]
        return {**store.alias_view(m, k), "person": cid, "group": m.name[cid]}
    return {"kind": k[0], "alias": k[1], "name": k[1]}


def kartlar(store, tur: str = "hepsi") -> dict:
    """→ {items: bekleyen kartlar (etkiye göre), son: son kararlar (geri alma), sayilar: tür → bekleyen}."""
    if tur not in ("hepsi",) + TURLER:
        raise ValueError
    m = store.model()
    eff = store.decisions.effective()
    items, son = [], []
    for x in adaylar(store):
        if x["a"] not in m.aliases:          # aday kişi bu veride yok
            continue
        d = eff.get(ordered(x["a"], x["b"]))
        kart = {"id": x["id"], "tur": x["tur"], "etki": x["etki"], "guven": round(x["guven"], 2), "yontem": x["yontem"],
                "a": _taraf(store, m, x["a"]), "b": {"kind": x["b"][0], "alias": x["b"][1]}, "ozet": x["ozet"]}
        if d:
            son.append({**kart, "karar": d["verdict"], "karar_id": d["id"], "at": d["at"]})
        else:
            items.append(kart)
    for v in store.matches("pending")["items"]:
        top = sum(v["a"]["totals"].values()) + sum(v["b"]["totals"].values())
        items.append({"id": f"a{v['a']['kind']}:{v['a']['alias']}|{v['b']['kind']}:{v['b']['alias']}", "tur": "alias",
                      "etki": top, "guven": round(v["confidence"], 2), "yontem": v["method_label"],
                      "a": v["a"], "b": v["b"], "ozet": {}})
    for d in reversed(store.decisions.all()):
        if len(son) >= SON_KARAR * 3:
            break
        a, b = (d["a_kind"], d["a_alias"]), (d["b_kind"], d["b_alias"])
        if d["undone_at"] or a[0] in KUYRUK_KIND or b[0] in KUYRUK_KIND or a not in m.aliases or b not in m.aliases:
            continue
        if eff.get(ordered(a, b), {}).get("id") != d["id"]:
            continue
        son.append({"id": f"d{d['id']}", "tur": "alias", "a": _taraf(store, m, a), "b": _taraf(store, m, b),
                    "karar": d["verdict"], "karar_id": d["id"], "at": d["at"]})
    sayilar = {t: sum(1 for x in items if x["tur"] == t) for t in TURLER}
    items.sort(key=lambda x: (-x["etki"], x["id"]))
    son.sort(key=lambda x: x["at"], reverse=True)
    if tur != "hepsi":
        items = [x for x in items if x["tur"] == tur]
    return {"items": items[:200], "son": son[:SON_KARAR], "sayilar": sayilar}


def gecerli(store, a, b) -> bool:
    """Yüz/Instagram kararı yalnız kuyruktaki bir aday çifti için yazılır."""
    c = ordered(a, b)
    return any(ordered(x["a"], x["b"]) == c for x in adaylar(store))


_RENK = ("#c9d6df", "#d8cfc4", "#cfd8c4", "#d6c9df", "#dfd2c9", "#c4d6d8")


def kirpik(store, yol: str) -> tuple[bytes, str] | None:
    """Kırpık yüz: gerçekte CFV_KIRPIK/<küme>/<n>.jpg; örnek veride yüz olmayan düz SVG yer tutucu."""
    if not KIRPIK_YOL.fullmatch(yol):
        return None
    if store.require_synthetic:
        k, n = yol.split("/")
        r = _RENK[(sum(map(ord, k)) + int(n[:-4])) % len(_RENK)]
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 80"><rect width="80" height="80" fill="{r}"/>'
               '<circle cx="40" cy="32" r="14" fill="#fff" opacity=".7"/><rect x="18" y="52" width="44" height="28" '
               'rx="14" fill="#fff" opacity=".7"/></svg>')
        return svg.encode(), "image/svg+xml"
    kok = kirpik_kok()
    if kok is None:
        return None
    izinli = {k for x in adaylar(store) for k in (x["ozet"].get("kirpik") or [])}
    if yol not in izinli:
        return None
    p = (kok / yol).resolve()
    if kok.resolve() not in p.parents or not p.is_file():
        return None
    return p.read_bytes(), "image/jpeg"
