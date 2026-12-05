"""Günlük elle kayıt + plan deposu (PLAN §4.1–4.4, Faz 2). Ekle-yalnız JSONL: hiçbir satır silinmez/üzerine yazılmaz.

Yer: CFV_SITE_KAYIT (varsayılan /var/lib/cfv-site/kayit — servis yalnız StateDirectory'ye yazabilir; veri klasörüne
yazılmaz). Sentetik kipte ayrı bir geçici dizin kullanılır (gerçek kayıtla karışmaz).

    elle/<g>.jsonl   olaylar: blok_bas, blok_bitti, sayilir, tahmin, tahmin_gec, soru, askiya, sessiz,
                     mola_don, mola_uzat, plan_basladim, plan_atla, bildirim
    plan/<g>.jsonl   her satır planın tam bir sürümü {"ts", "bloklar": [{id, a, b, kat}]}; son satır geçerli

Yalnız kategori, saat ve sayı tutulur; serbest metin alanı yok (her alan beyaz listeden geçer).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

PLAN_KAT = ("Ders", "Üretim", "Operasyon", "Öğrenme", "Diğer")
SORULAR = (("pc_disi_ders", "PC dışında ders çalıştın mı?", ("evet", "hayir")),
           ("okulda", "Bugün okulda mıydın?", ("evet", "hayir")),
           ("gun_nasil", "Gün nasıldı?", ("1", "2", "3", "4", "5")))
SORU_ID = {s[0]: s[2] for s in SORULAR}
TURLER = {"blok_bas", "blok_bitti", "sayilir", "tahmin", "tahmin_gec", "soru", "askiya", "sessiz", "mola_don",
          "mola_uzat", "plan_basladim", "plan_atla", "bildirim"}
KAT_RE = re.compile(r"^[a-z0-9-]{1,24}$")
ELLE_BLOK_EN_UZUN = 4 * 3600        # Bitti'ye basılmazsa 4 sa sonra kendiliğinden kapanır
_kilit = threading.Lock()


def kok(sentetik: bool) -> Path:
    if sentetik:
        return Path(os.environ.get("CFV_SITE_KAYIT_SENTETIK") or Path(tempfile.gettempdir()) / "cfv-site-sentetik-kayit")
    return Path(os.environ.get("CFV_SITE_KAYIT", "/var/lib/cfv-site/kayit"))


def _g(g) -> str:
    g = g.isoformat() if isinstance(g, dt.date) else str(g)
    dt.date.fromisoformat(g)            # doğrula (yol enjeksiyonu yok)
    return g


def _oku(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for satir in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(satir))
        except ValueError:
            continue
    return out


def _ekle(p: Path, kayit: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _kilit, open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(kayit, ensure_ascii=False, separators=(",", ":")) + "\n")


# ------------------------------------------------------------------------------------------- doğrulama
def _sayi(v, lo: float, hi: float) -> float:
    x = float(v)
    if not (lo <= x <= hi):
        raise ValueError("aralık")
    return x


def temizle(d: dict) -> dict:
    """İstemciden gelen olayı beyaz listeye indirger. Bilinmeyen alan atılır; serbest metin kabul edilmez."""
    tur = str(d.get("tur", ""))
    if tur not in TURLER - {"bildirim"}:
        raise ValueError("tur")
    o: dict = {"tur": tur}
    if tur == "blok_bas":
        o["dk"] = int(_sayi(d.get("dk", 25), 5, 240))
        kat = str(d.get("kat") or "odak")
        o["kat"] = kat if KAT_RE.match(kat) else "odak"
    elif tur == "sayilir":
        kat = str(d.get("kat", ""))
        if not KAT_RE.match(kat):
            raise ValueError("kat")
        o["kat"] = kat
    elif tur == "tahmin":
        o["dk"] = int(round(_sayi(d["dk"], 0, 16 * 60) / 15) * 15)
    elif tur == "soru":
        sid, cv = str(d.get("id", "")), str(d.get("cevap", ""))
        if sid not in SORU_ID or cv not in SORU_ID[sid]:
            raise ValueError("soru")
        o.update(id=sid, cevap=cv)
    elif tur == "askiya":
        o["acik"] = bool(d.get("acik", True))
    elif tur == "sessiz":
        o["dk"] = int(_sayi(d.get("dk", 60), 0, 24 * 60))      # 0 = sessizi kaldır
    elif tur == "mola_uzat":
        o["dk"] = int(_sayi(d.get("dk", 10), 5, 60))
    elif tur in ("plan_basladim", "plan_atla"):
        o["id"] = str(d.get("id", ""))[:12]
        if not re.fullmatch(r"[a-z0-9]{1,12}", o["id"]):
            raise ValueError("id")
    return o


def plan_temizle(bloklar: list) -> list[dict]:
    out = []
    for i, b in enumerate(bloklar[:12]):
        a = round(_sayi(b["a"], 0, 24) * 4) / 4
        s = round(_sayi(b["b"], 0, 24) * 4) / 4
        if s - a < 0.25:
            raise ValueError("kısa blok")
        kat = str(b.get("kat", "Diğer"))
        if kat not in PLAN_KAT:
            raise ValueError("kat")
        bid = str(b.get("id") or f"b{i}")[:12]
        if not re.fullmatch(r"[a-z0-9]{1,12}", bid):
            bid = f"b{i}"
        out.append({"id": bid, "a": a, "b": s, "kat": kat})
    return sorted(out, key=lambda x: x["a"])


# ------------------------------------------------------------------------------------------- yazma
def olay(g, d: dict, sentetik: bool, ts: float | None = None) -> dict:
    o = {"ts": round(ts or time.time(), 1), **d}
    _ekle(kok(sentetik) / "elle" / f"{_g(g)}.jsonl", o)
    return o


def plan_yaz(g, bloklar: list, sentetik: bool, ts: float | None = None) -> list[dict]:
    temiz = plan_temizle(bloklar)
    _ekle(kok(sentetik) / "plan" / f"{_g(g)}.jsonl", {"ts": round(ts or time.time(), 1), "bloklar": temiz})
    return temiz


# ------------------------------------------------------------------------------------------- okuma
def plan(g, sentetik: bool) -> list[dict] | None:
    """Geçerli plan (son sürüm); hiç plan yoksa None (boş liste = planı bilerek boşaltmış)."""
    s = _oku(kok(sentetik) / "plan" / f"{_g(g)}.jsonl")
    return s[-1]["bloklar"] if s else None


def plan_surum_sayisi(g, sentetik: bool) -> int:
    return len(_oku(kok(sentetik) / "plan" / f"{_g(g)}.jsonl"))


def durum(g, sentetik: bool, simdi_ts: float | None = None) -> dict:
    """Günün olaylarından anlık durum."""
    now = simdi_ts or time.time()
    D = {"elle_blok": None, "elle_bloklar": [], "sayilir": [], "tahmin": None, "tahmin_gec": False, "sorular": {},
         "askida": False, "sessiz_bit": None, "mola_don": None, "mola_uzat": 0, "plan_basladim": set(),
         "plan_atla": set(), "bildirimler": []}
    acik = None
    for o in _oku(kok(sentetik) / "elle" / f"{_g(g)}.jsonl"):
        t, ts = o.get("tur"), o.get("ts", 0)
        if t == "blok_bas":
            if acik:
                D["elle_bloklar"].append({**acik, "bit": ts})
            acik = {"bas": ts, "dk": o.get("dk", 25), "kat": o.get("kat", "odak")}
        elif t == "blok_bitti" and acik:
            D["elle_bloklar"].append({**acik, "bit": ts})
            acik = None
        elif t == "sayilir" and o.get("kat") not in D["sayilir"]:
            D["sayilir"].append(o["kat"])
        elif t == "tahmin" and D["tahmin"] is None:          # ilk kilit geçerli (sonradan değişmez)
            D["tahmin"] = {"dk": o["dk"], "ts": ts}
        elif t == "tahmin_gec":
            D["tahmin_gec"] = True
        elif t == "soru":
            D["sorular"][o["id"]] = o["cevap"]
        elif t == "askiya":
            D["askida"] = bool(o.get("acik"))
        elif t == "sessiz":
            D["sessiz_bit"] = ts + o["dk"] * 60 if o.get("dk") else None
        elif t == "mola_don":
            D["mola_don"] = ts
        elif t == "mola_uzat":
            D["mola_uzat"] += o.get("dk", 10)
        elif t == "plan_basladim":
            D["plan_basladim"].add(o["id"])
        elif t == "plan_atla":
            D["plan_atla"].add(o["id"])
        elif t == "bildirim":
            D["bildirimler"].append({"ts": ts, "neden": o.get("neden")})
    if acik:
        if now - acik["bas"] < ELLE_BLOK_EN_UZUN:
            D["elle_blok"] = acik
        else:
            D["elle_bloklar"].append({**acik, "bit": acik["bas"] + ELLE_BLOK_EN_UZUN})
    if D["sessiz_bit"] and D["sessiz_bit"] <= now:
        D["sessiz_bit"] = None
    return D


OLCUM_MOD = {"sabah", "gun", "aksam", "kapandi", "plan"}
YOL_RE = re.compile(r"^/[a-z0-9/_-]{0,40}$")


def olcum_yolu(sentetik: bool) -> Path:
    if sentetik:
        return kok(True) / "olay.jsonl"
    return Path(os.environ.get("CFV_SITE_OLAY", "/var/lib/cfv-site/olay.jsonl"))


def olcum(d: dict, sentetik: bool, ts: float | None = None) -> dict:
    """PLAN §10 ölçüm olayı: yalnız ts, yol, mod, gorunur_ms, katman, eylem, ilk_eylem_ms. İçerik/değer yazılmaz."""
    o: dict = {"ts": round(ts or time.time(), 1)}
    yol = str(d.get("yol", "/"))
    yol = re.sub(r"\d{4}-\d{2}-\d{2}", "g", yol)           # tarih yazılmaz: /gun/g
    if not YOL_RE.match(yol):
        raise ValueError("yol")
    o["yol"] = yol
    if d.get("mod") is not None:
        if d["mod"] not in OLCUM_MOD:
            raise ValueError("mod")
        o["mod"] = d["mod"]
    for k, hi in (("gorunur_ms", 86_400_000), ("ilk_eylem_ms", 86_400_000), ("katman", 3)):
        if d.get(k) is not None:
            o[k] = int(_sayi(d[k], 0, hi))
    if d.get("eylem") is not None:
        e = str(d["eylem"])
        if not re.fullmatch(r"[a-z_]{1,24}", e):
            raise ValueError("eylem")
        o["eylem"] = e
    _ekle(olcum_yolu(sentetik), o)
    return o


def askida_gunler(gunler: list[str], sentetik: bool) -> set[str]:
    """Normal bandından çıkarılacak askıdaki günler (yalnız kayıt dosyası olanlar okunur)."""
    d = kok(sentetik) / "elle"
    if not d.is_dir():
        return set()
    var = {p.stem for p in d.glob("*.jsonl")}
    return {g for g in gunler if g in var and durum(g, sentetik)["askida"]}
