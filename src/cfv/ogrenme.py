"""Öğrenme ölçüsü: agent konuşmasının TARZINA göre öğrenme süresi (kova sözlüğüne ya da agent adına göre değil).

    python -m cfv.ogrenme sinifla [--embed] [--dry-run]   gece zinciri (zihin'den sonra); --embed: bge-m3 (GPU)
    python -m cfv.ogrenme hafta [--hafta 2026-W49]         haftalık özet (JSON, metin yok)
    python -m cfv.ogrenme ornek --n 40 [--tohum 7]         doğrulama için parça örneği EKRANA basar (dosyaya yazmaz)

Ne öğrenme sayılır: Tuna soru soruyor ("nasıl/neden/nedir"), açıklama istiyor, kavramı anlamaya çalışıyor, agent
anlatıyor ya da onu sınıyor (soru çöz, cevabım doğru mu). Ne sayılmaz: iş verme, onay/review, hata düzeltme,
koordinasyon. Sınıflama HER agentta yapılır; "öğreten agent" listesi yalnız öncüldür (logit'e +ONCUL eklenir).

Yöntem:
  1. Tur = zihin .ara/etiketli.jsonl'deki tek prompt. Ucuz özellikler: soru işareti, neden/nasıl/why/how, ilk/son
     fiil emir kipi mi, kod bloğu payı, öğrenme/yönetme kalıp puanı, uzunluk, kısa tepki, zihin kovası (one-hot).
  2. --embed: bge-m3 vektörü (GPU, hash anahtarlı önbellek) + ucuz özellikler → lojistik regresyon (kalibre; sınıf
     ağırlığı yok). Eğitim: config/ogrenme-etiket.tsv'deki EL ETİKETLİ turlar (tur anahtarı + 0/1, metin yok),
     ayrık hafta HARİÇ; 5 katlı çapraz doğrulama eğitim turlarına sızıntısız p verir. El etiketi yoksa güçlü kural
     puanları (|puan| ≥ ZAYIF_ESIK) zayıf etiket olur. --embed yoksa yalnız kural puanı.
  3. Parça = aynı agentla 30 dk pencere (ilk prompttan itibaren). Parça logit'i = tur logit'lerinin ağırlıklı
     ortalaması (kısa tepkiler ¼ ağırlık) + öğreten agent öncülü (ağaçta ataya göre; "oncul": sayı ya da "oto" =
     eğitim parçalarında CV p ile seçilir). logit > 0 → öğrenme.
  4. Süre = zihin'in dikkat süresi (prompt dk; ajanlar arası çift sayım yok). Ders ayrıca zihin DERS kovası.
  5. Laptop (lush/wush) öğreten agentlarının metni sunucuda yok: worktrack'te o terminalin odak süresi × sunucudaki
     öğreten-agent parçalarının öğrenme payı → "laptop tahmini" (düşük güven; ayrı sütun).
  6. Doğrulama + güven aralığı: config ayrik_hafta (ör. 2026-W49) eğitime hiç girmez; o haftanın el etiketli
     turlarıyla tur ve parça doğruluğu (Wilson %90). Parça karışıklık matrisi → isabet P ve kaçırma F için
     Beta(Jeffreys) → Monte Carlo: gerçek ≈ P·L + F·N (L, N tahmini öğrenme/yönetme süresi), %90 aralık.

Girdi (SALT OKUNUR): CFV_ZIHIN (.ara/etiketli.jsonl, .ara/bp_status.json, .ara/bp_archive.json, gunluk.tsv),
CFV_AGENTBOOK, raw/worktrack (cfv.sources.worktrack), <CFV_DATA>/config/ogrenme.json (öğreten agent listesi; repo
dışı, 600).
Çıktı (<CFV_DATA>/processed/ogrenme/, 600; HAM METİN YOK): parcalar.tsv, gunluk.tsv, ozet.json (haftalık; cfv-site
ve hakem buradan okur), .vektor/ (embedding önbelleği).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

from cfv import db
from cfv.timeutil import DEFAULT_TZ

SURUM = 1
PENCERE_DK = 30.0
ONCUL = 0.75                 # öğreten agent öncülü (logit)
KISA_AGIRLIK = 0.25          # kısa tepki promptlarının parça ortalamasındaki ağırlığı
KISA_NEDEN = {"kisa", "kisa-onay"}
ZAYIF_ESIK = 1.5             # embedding sınıflayıcısı için zayıf etiket eşiği
GUN_SINIRI_SAAT = 4          # zihin ile aynı: 00:00–03:59 önceki gün
UST = {"server-main", "blueprint"}

_TR = str.maketrans("ıİşŞğĞçÇöÖüÜâÂîÎ", "iisSgGcCoOuUaAiI")


def katla(s: str) -> str:
    """Küçük harf + Türkçe harfleri ASCII'ye katla (kalıplar ASCII yazılır, 'nasil' ve 'nasıl' ikisi de tutar)."""
    return (s or "").replace("İ", "i").replace("I", "ı").lower().translate(_TR)


# (desen, ağırlık): + öğrenme, − yönetme/üretim. Desenler katlanmış metinde aranır.
KALIPLAR = [(re.compile(p), w) for p, w in [
    (r"\banlat", 2.0), (r"\bacikla", 2.0), (r"ne demek", 2.0), (r"\bnedir\b", 1.5), (r"ne ise yar", 1.5),
    (r"nasi?l calis", 2.0), (r"\b(neden|niye|nicin)\b", 1.0), (r"fark(i|lari)? (ne|ney)", 2.0),
    (r"anlamad|anlamiyor|anlayamad|kafam karis|kavrayam", 2.0), (r"mantig", 1.0),
    (r"merak ed|merak etti|merakim", 1.5), (r"ogrenmek|ogrenmem\b|ogreneyim|ogret", 1.5),
    (r"soru (sor|coz)|beni (test|sina)|\bquiz|alistirma|ornek (ver|soru)|ornekle", 2.0),
    (r"\bpaper|makale|okuyabilece|kaynak (oner|ver)|video var mi|izleyebilece", 1.5),
    (r"\bsence\b|ne dusunuyorsun|tartis", 0.75),
    (r"dogru mu\b|dogru muyum|yanlis miyim|cevabim|cozumum", 1.5),
    (r"nasi?l (yani|oluyor|olur|bul|hesap|turet|cikar|baglan|ispat)", 1.5),
    (r"kavram|teori|ispat|kanit|formul|turev|integral|matris|denklem|olasilik|teorem|lemma", 1.0),
    (r"durum (ne|nedir)|napti(n|niz)|ne yaptin|bitti mi|baslattin mi|ne alemde|ne oldu\b", -2.0),
    (r"\bcommit|\bpush\b|deploy|\bmerge|\bpr\b|branch|\brepo\b", -2.0),
    (r"\bbp\b|server-?main|agent|\bsub\b|subagent|orkestr|kuyrug|mesaj at|\bsoyle\b|ilet\b|workflow", -1.5),
    (r"\b(yap|ekle|duzelt|sil|kur|guncelle|calistir|baslat|gonder|degistir|olustur|hazirla|kaldir|yukle|indir|"
     r"ayarla|bastir|yaz)(sana|in|abilir misin|ar misin|alim|)\b", -1.0),
    (r"olmamis|bok gibi|berbat|\bhala\b|\byine\b|calismiyor|\bhata\b|bozul|\bfix", -1.5),
    (r"\bsite|arayuz|tasarim|\blogo|\brenk|sayfa", -0.75),
    (r"siparis|fiyat|stok|tedarik|kargo|fatura|\bmail|whatsapp|\bgrup|teklif|odeme", -1.0),
    (r"^\s*(tamam|devam|evet|ok|olur|onay|hayir|tm|eyw|tesekkur)\W*$", -1.0),
]]
KOVA_PUAN = {"OGRENME": 1.0, "DERS": 0.5, "URETIM": -0.25, "REVIEW": -0.5, "OPERASYON": -1.0, "BUROKRASI": -1.0,
             "META": -1.0, "KISISEL": -0.5}
SORU = re.compile(r"\?\s*$|\b(mi|mu|mı|mü)\s*\??\s*$")


def kural_puani(metin: str, kova: str | None = None) -> float:
    t = katla(metin)
    p = sum(w for rx, w in KALIPLAR if rx.search(t))
    if SORU.search((metin or "").strip().lower()) and p >= 0:
        p += 0.5
    return p + KOVA_PUAN.get(kova or "", 0.0)


def _sig(x: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, x))))


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


# ------------------------------------------------------------------------------------------- yollar / config
def _p(ad: str, vars_: str) -> Path:
    return Path(os.environ.get(ad, vars_))


def zihin_dir() -> Path:
    return _p("CFV_ZIHIN", "/srv/cfv/zihin")


def cikti_dir() -> Path:
    return db.data_dir() / "processed" / "ogrenme"


def config_oku(p: Path | None = None) -> dict:
    """<CFV_DATA>/config/ogrenme.json: {"ogretici": [ad, ...], "ogretici_desen": [regex, ...], "oncul": 0.75 | "oto",
    "ayrik_hafta": "YYYY-Www" (el etiketleri eğitime girmez, yalnız doğrulama)}."""
    p = p or db.data_dir() / "config" / "ogrenme.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"ogretici": list(d.get("ogretici") or []), "ogretici_desen": list(d.get("ogretici_desen") or []),
            "oncul": d.get("oncul", ONCUL), "ayrik_hafta": d.get("ayrik_hafta")}


class Agac:
    """Agent → ebeveyn (bp status/archive önbelleği + agentbook). Öğreten: kendisi ya da herhangi bir atası listede."""

    def __init__(self, par: dict[str, str | None], ogretici: list[str], desen: list[str] | None = None):
        self.par = par
        self.liste = set(ogretici)
        self.desen = [re.compile(d) for d in (desen or [])]

    @classmethod
    def yukle(cls, cfg: dict, zdir: Path | None = None) -> Agac:
        zdir = zdir or zihin_dir()
        par: dict[str, str | None] = {}
        try:
            for a in json.loads((zdir / ".ara" / "bp_status.json").read_text())["agents"]:
                par[a["name"]] = a.get("parent")
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            for x in json.loads((zdir / ".ara" / "bp_archive.json").read_text()):
                a = x.get("agent", x)
                par.setdefault(a["name"], a.get("parent"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        try:
            ab = json.loads(_p("CFV_AGENTBOOK", "/srv/server-main/agentbook.json").read_text())
            for a in ab.get("agents", []):
                if isinstance(a, dict) and a.get("name"):
                    par.setdefault(a["name"], a.get("parent"))
        except (OSError, ValueError, AttributeError):
            pass
        return cls(par, cfg["ogretici"], cfg["ogretici_desen"])

    def zincir(self, n: str) -> list[str]:
        out, seen = [], set()
        while n and n not in seen and n not in UST:
            seen.add(n)
            out.append(n)
            n = self.par.get(n)
        return out

    def ogretici(self, n: str) -> str | None:
        """Agent öğreten listede (kendisi/atası/desen) ise eşleşen ad, değilse None. Ağaçta yoksa ön ek: x-…"""
        for a in self.zincir(n):
            if a in self.liste or any(d.search(a) for d in self.desen):
                return a
        if n not in self.par:
            for x in self.liste:
                if n.startswith(x + "-"):
                    return x
        return None


# ------------------------------------------------------------------------------------------- prompt / parça
def promptlar(p: Path | None = None) -> list[dict]:
    """etiketli.jsonl → [{ts, gun, agent, kok, dk, kova, neden, krk, metin}] ts sırasında. Metin yalnız bellekte."""
    p = p or zihin_dir() / ".ara" / "etiketli.jsonl"
    out = []
    with p.open(encoding="utf-8") as fh:
        for satir in fh:
            try:
                r = json.loads(satir)
            except ValueError:
                continue
            if not r.get("ts") or not r.get("gun"):
                continue
            out.append({"ts": r["ts"], "gun": r["gun"], "agent": r.get("agent") or "?", "kok": r.get("kok") or "?",
                        "dk": float(r.get("dk") or 0.0), "kova": r.get("kova"), "neden": r.get("neden"),
                        "krk": int(r.get("krk") or 0), "metin": r.get("metin") or r.get("ic") or ""})
    out.sort(key=lambda r: r["ts"])
    return out


def parcala(P: list[dict], pencere_dk: float = PENCERE_DK) -> list[list[int]]:
    """Aynı agentla ilk prompttan itibaren pencere_dk'lık pencereler → prompt indeks listeleri (başlangıç sırasında)."""
    acik: dict[str, tuple[dt.datetime, list[int]]] = {}
    out: list[list[int]] = []
    for i, r in enumerate(P):
        t = dt.datetime.fromisoformat(r["ts"])
        a = r["agent"]
        if a in acik and (t - acik[a][0]).total_seconds() < pencere_dk * 60:
            acik[a][1].append(i)
            continue
        acik[a] = (t, [i])
        out.append(acik[a][1])
    return out


def prompt_logit(r: dict, p_tur: float | None) -> float:
    """Tur logit'i: model olasılığı varsa onun logit'i (model zaten ucuz kural özelliklerini içerir), yoksa kural
    puanı (embedding'siz yedek yol)."""
    if p_tur is None:
        return max(-4.0, min(4.0, kural_puani(r["metin"], r["kova"])))
    return _logit(p_tur)


def kisa_mi(r: dict) -> bool:
    return r.get("neden") in KISA_NEDEN or r.get("krk", 0) < 25


def parca_sinifla(P: list[dict], idx: list[int], pemb: list[float | None] | None, oncul: float) -> dict:
    ag = [KISA_AGIRLIK if kisa_mi(P[i]) else 1.0 for i in idx]
    lg = [prompt_logit(P[i], pemb[i] if pemb else None) for i in idx]
    kural = sum(w * max(-4.0, min(4.0, kural_puani(P[i]["metin"], P[i]["kova"]))) for w, i in zip(ag, idx)) / sum(ag)
    emb = (sum(w * pemb[i] for w, i in zip(ag, idx)) / sum(ag)) if pemb and all(pemb[i] is not None for i in idx) \
        else None
    skor = sum(w * x for w, x in zip(ag, lg)) / sum(ag) + oncul
    return {"kural": kural, "emb": emb, "skor": skor, "ogrenme": skor > 0}


# ------------------------------------------------------------------------------------------- ucuz özellikler
EMIR_KOK = ("yap", "ekle", "duzelt", "sil", "kur", "guncelle", "calistir", "baslat", "gonder", "degistir",
            "olustur", "hazirla", "kaldir", "yukle", "indir", "ayarla", "bastir", "yaz", "bak", "at", "ac", "kapat",
            "kontrol et", "incele", "arastir", "bul", "listele", "goster", "ver", "getir", "tasi", "kopyala", "oku",
            "sor", "soyle", "ilet", "devam et", "bitir", "tamamla", "test et", "dene", "commitle", "pushla")
_EMIR = re.compile(r"^(?:" + "|".join(re.escape(k) for k in EMIR_KOK)
                   + r")(?:sana|sene|in|iniz|abilir misin|ar misin|er misin|ir misin|)$")
_SONEK_EMIR = re.compile(r"\w(?:sana|sene)$")
_KOD = re.compile(r"[{};<>=/\\]|^\s*(?:\$|#|def |import |from |sudo |cd |git )")


def emir_mi(metin: str) -> bool:
    """İlk 3 ya da son 2 sözcükten biri emir kipinde mi (Türkçede yüklem sonda; 'şunu yap' / 'yap şunu')."""
    t = re.findall(r"[a-z0-9]+(?: et| misin)?", katla(metin))
    aday = t[:3] + t[-2:]
    return any(_EMIR.match(w) or _SONEK_EMIR.search(w) for w in aday)


def kod_payi(metin: str) -> float:
    s = metin or ""
    if not s:
        return 0.0
    blok = sum(len(m) for m in re.findall(r"```.*?```", s, re.S))
    satir = sum(len(ln) for ln in s.splitlines() if _KOD.search(ln) and "```" not in ln)
    return min(1.0, (blok + satir * 0.5) / len(s))


SORU_SOZ = re.compile(r"\b(neden|niye|nasil|nasi|why|how|what|nedir|ne demek)\b")


def ozellik(r: dict) -> list[float]:
    """Ucuz kural özellikleri (embedding'e eklenir): soru işareti, neden/nasıl/why/how, emir kipi, kod payı,
    kalıp puanı (öğrenme +, yönetme −), uzunluk, kısa tepki, zihin kovası (tek sıcak)."""
    m = r["metin"] or ""
    t = katla(m)
    kal = sum(w for rx, w in KALIPLAR if rx.search(t))
    return [float("?" in m), float(bool(SORU_SOZ.search(t))), float(emir_mi(m)), kod_payi(m),
            max(-4.0, min(4.0, kal)) / 4, min(len(m), 600) / 600, float(kisa_mi(r))] + \
           [float(r.get("kova") == k) for k in KOVA_PUAN]


def tur_anahtari(r: dict) -> str:
    return hashlib.sha1(f"{r['agent']}|{r['ts']}".encode()).hexdigest()[:10]


def iso_hafta(gun: str) -> str:
    y, w, _ = dt.date.fromisoformat(gun).isocalendar()
    return f"{y}-W{w:02d}"


def etiket_oku(p: Path | None = None) -> dict[str, int]:
    """<CFV_DATA>/config/ogrenme-etiket.tsv: tur_anahtari \t 0|1 (1 = öğrenme). El etiketi; metin yok."""
    p = p or db.data_dir() / "config" / "ogrenme-etiket.tsv"
    out = {}
    if p.is_file():
        for ln in p.read_text(encoding="utf-8").splitlines():
            x = ln.split()
            if len(x) >= 2 and x[1] in ("0", "1"):
                out[x[0]] = int(x[1])
    return out


# ------------------------------------------------------------------------------------------- embedding (isteğe bağlı)
def _metin_hazirla(s: str) -> str:
    s = re.sub(r"https?://\S+", " link ", s or "")
    return re.sub(r"\s+", " ", s).strip()[:600] or "."


def vektorler(P: list[dict], onbellek: Path):
    """bge-m3 (GPU, fp16) vektörleri; metin hash'i anahtarlı önbellek (yalnız eksikler kodlanır). numpy dizi döner.
    Yalnız /srv/cfv/embed/.venv gibi sentence-transformers olan ortamda çalışır."""
    import numpy as np

    metin = [_metin_hazirla(r["metin"]) for r in P]
    anah = [hashlib.sha1(t.encode()).hexdigest()[:16] for t in metin]
    onbellek.mkdir(mode=0o700, parents=True, exist_ok=True)
    f = onbellek / "bge-m3.npz"
    eski: dict = {}
    if f.is_file():
        z = np.load(f)
        eski = dict(zip(z["anah"].tolist(), z["vek"]))
    eksik = sorted({a: t for a, t in zip(anah, metin) if a not in eski}.items())
    if eksik:
        import torch
        from sentence_transformers import SentenceTransformer
        torch.set_num_threads(2)
        m = SentenceTransformer("BAAI/bge-m3", device="cuda" if torch.cuda.is_available() else "cpu",
                                model_kwargs={"torch_dtype": torch.float16})
        m.max_seq_length = 256
        E = m.encode([t for _, t in eksik], batch_size=64, normalize_embeddings=True, convert_to_numpy=True,
                     show_progress_bar=False)
        for (a, _), v in zip(eksik, E):
            eski[a] = v.astype(np.float16)
        del m
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        tut = set(anah)
        ks = sorted(k for k in eski if k in tut)
        tmp = onbellek / "bge-m3.tmp.npz"
        with open(tmp, "wb") as fh:
            np.savez(fh, anah=np.array(ks), vek=np.stack([eski[k] for k in ks]))
        os.chmod(tmp, 0o600)
        os.replace(tmp, f)
    return np.stack([eski[a] for a in anah]).astype(np.float32)


def tur_olasilik(P: list[dict], X, etiket: dict[str, int], ayrik: str | None) -> tuple[list[float], dict]:
    """Lojistik regresyon (bge-m3 + ucuz özellikler) el etiketli turlarla eğitilir; ayrık haftanın etiketleri
    EĞİTİME GİRMEZ (aynı oturumdan sızıntı olmasın) ve yalnız değerlendirmede kullanılır. Etiket yoksa zayıf
    etiket (güçlü kural puanı) ile çapraz katlamalı eğitim. Döner: her tur p, bilgi (_cv: etiketli eğitim turlarının çapraz katlamalı p'si;
    öncül seçimi sızıntısız)."""
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold

    F = np.array([ozellik(r) for r in P], dtype=np.float32)
    Z = np.hstack([X, F * 3.0])          # ucuz özellikler birim normlu vektöre göre ölçeklenir
    anah = [tur_anahtari(r) for r in P]
    hafta = [iso_hafta(r["gun"]) for r in P]
    egit = np.array([i for i, a in enumerate(anah) if a in etiket and hafta[i] != ayrik], dtype=int)
    bilgi: dict = {"egitim_tur": int(len(egit)), "ayrik_hafta": ayrik}
    clf = LogisticRegression(C=0.5, max_iter=5000)     # dengesiz ağırlık YOK: olasılık kalibre kalsın (süre tahmini)
    if len(egit) >= 40 and 10 <= sum(etiket[anah[i]] for i in egit) <= len(egit) - 10:
        y = np.array([etiket[anah[i]] for i in egit])
        cv = np.zeros(len(egit))
        for tr, te in StratifiedKFold(5, shuffle=True, random_state=0).split(egit, y):
            clf.fit(Z[egit[tr]], y[tr])
            cv[te] = clf.predict_proba(Z[egit[te]])[:, 1]
        bilgi.update(kaynak="el etiketi", egitim_ogrenme=int(y.sum()),
                     cv_dogruluk=round(float(((cv > .5) == y).mean()), 3))
        clf.fit(Z[egit], y)
        p = clf.predict_proba(Z)[:, 1]
        bilgi["_cv"] = {int(i): float(v) for i, v in zip(egit, cv)}
        return p.tolist(), bilgi
    k = np.array([kural_puani(r["metin"], r["kova"]) for r in P])
    egit = np.where(np.abs(k) >= ZAYIF_ESIK)[0]
    y = (k[egit] > 0).astype(int)
    if len(set(y)) < 2 or min(np.bincount(y)) < 10:
        return [0.5] * len(P), {**bilgi, "kaynak": "yok"}
    p = np.full(len(P), np.nan)
    for tr, te in StratifiedKFold(5, shuffle=True, random_state=0).split(egit, y):
        clf.fit(Z[egit[tr]], y[tr])
        p[egit[te]] = clf.predict_proba(Z[egit[te]])[:, 1]
    clf.fit(Z[egit], y)
    diger = np.setdiff1d(np.arange(len(P)), egit)
    if len(diger):
        p[diger] = clf.predict_proba(Z[diger])[:, 1]
    return p.tolist(), {**bilgi, "kaynak": "zayıf etiket (kural)"}


def wilson(k: int, n: int, z: float = 1.645) -> tuple[float, float] | None:
    """%90 Wilson aralığı."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 3), round(c + h, 3)


def ayrik_degerlendir(P: list[dict], pemb: list[float] | None, parcalar: list[dict], idxler: list[list[int]],
                      etiket: dict[str, int], ayrik: str | None) -> dict:
    """Ayrık haftanın el etiketli turları: tur doğruluğu (model p > .5) ve parça doğruluğu (parça gerçeği = etiketli
    turların ağırlıklı ortalaması > .5; kısa tepki ¼). P/F sayımları güven aralığına gider."""
    if not ayrik:
        return {}
    k = n = 0
    for i, r in enumerate(P):
        a = tur_anahtari(r)
        if a in etiket and iso_hafta(r["gun"]) == ayrik and pemb is not None:
            n += 1
            k += int((pemb[i] > .5) == bool(etiket[a]))
    tp = fp = fn = tn = 0
    for x, idx in zip(parcalar, idxler):
        if iso_hafta(x["gun"]) != ayrik:
            continue
        et = [(KISA_AGIRLIK if kisa_mi(P[i]) else 1.0, etiket[tur_anahtari(P[i])]) for i in idx
              if tur_anahtari(P[i]) in etiket]
        if not et:
            continue
        y = sum(w * v for w, v in et) / sum(w for w, _ in et) > .5
        if x["ogrenme"]:
            tp += y
            fp += not y
        else:
            fn += y
            tn += not y
    m = tp + fp + fn + tn
    return {"hafta": ayrik, "tur_n": n, "tur_dogru": k, "tur_dogruluk": round(k / n, 3) if n else None,
            "tur_ci90": wilson(k, n), "n": m, "dogru": tp + tn, "dogruluk": round((tp + tn) / m, 3) if m else None,
            "ci90": wilson(tp + tn, m), "tp": tp, "fp": fp, "fn": fn, "tn": tn}


# ------------------------------------------------------------------------------------------- laptop (worktrack)
LAPTOP_RE = re.compile(r"^(lush|wush)\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s*$")


def _gun(ts: float) -> str:
    return (dt.datetime.fromtimestamp(ts, DEFAULT_TZ) - dt.timedelta(hours=GUN_SINIRI_SAAT)).date().isoformat()


def laptop_odak(agac: Agac) -> tuple[dict[str, float], dict[str, dict[str, float]], str | None]:
    """Gün → öğreten laptop agentı (lush/wush) terminalinin odak dk; gün → {agent: dk}; son veri günü.
    1 sa'ten uzun tek pencere sayılmaz (açık kalmış olabilir). rush (sunucu) pencereleri metinle sayıldığı için
    burada sayılmaz."""
    try:
        from cfv.sources import worktrack as wt
        data = wt.load()
    except (OSError, ImportError):
        return {}, {}, None
    gun: dict[str, float] = defaultdict(float)
    ag: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    son = None
    for h in data["hostlar"].values():
        for r in h["rows"]:
            if not wt.is_active(r):
                continue
            s, e = wt.row_span(r)
            son = max(son or "", _gun(s))
            if e - s > wt.LONG_ROW:
                continue
            m = LAPTOP_RE.match((r.get("title") or "").strip())
            if not m or not agac.ogretici(m.group(2)):
                continue
            g = _gun(s)
            gun[g] += (e - s) / 60
            ag[g][m.group(1) + ":" + m.group(2)] += (e - s) / 60
    return dict(gun), {g: dict(v) for g, v in ag.items()}, son


# ------------------------------------------------------------------------------------------- doğrulama / aralık
def aralik(L: float, N: float, d: dict, n_mc: int = 4000, tohum: int = 0) -> tuple[float, float, float] | None:
    """Gerçek öğrenme ≈ P·L + F·N; P ~ Beta(tp+½, fp+½), F ~ Beta(fn+½, tn+½). Döner (orta, %5, %95)."""
    if not d or not d.get("n"):
        return None
    rnd = random.Random(tohum)
    xs = sorted(rnd.betavariate(d["tp"] + .5, d["fp"] + .5) * L + rnd.betavariate(d["fn"] + .5, d["tn"] + .5) * N
                for _ in range(n_mc))
    return xs[n_mc // 2], xs[int(n_mc * .05)], xs[int(n_mc * .95)]


# ------------------------------------------------------------------------------------------- hesap
def _tsv(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()
    if not lines:
        return []
    h = lines[0].split("\t")
    return [dict(zip(h, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def hesapla(P: list[dict], agac: Agac, cfg: dict, pemb: list[float] | None = None,
            laptop: tuple | None = None, yarim: set[str] | None = None) -> dict:
    """Parçalar + gün tablosu (metin içermez)."""
    parcalar = []
    oncul_pay = [0.0, 0.0]
    idxler = parcala(P)
    for idx in idxler:
        r0 = P[idx[0]]
        og = agac.ogretici(r0["agent"])
        s = parca_sinifla(P, idx, pemb, float(cfg["oncul"]) if og else 0.0)
        dk = sum(P[i]["dk"] for i in idx)
        ders = sum(P[i]["dk"] for i in idx if P[i]["kova"] == "DERS")
        bas = dt.datetime.fromisoformat(r0["ts"])
        parcalar.append({"id": tur_anahtari(r0), "gun": r0["gun"], "bas": bas.strftime("%H:%M"), "agent": r0["agent"],
                         "kok": r0["kok"], "ogretici": og or "", "prompt": len(idx), "dk": dk, "ders_dk": ders, **s})
        if og:
            oncul_pay[0] += dk * s["ogrenme"]
            oncul_pay[1] += dk
    pay = oncul_pay[0] / oncul_pay[1] if oncul_pay[1] else 0.0
    lgun, lag, lson = laptop or ({}, {}, None)
    G: dict[str, dict] = {}
    for x in parcalar:
        g = G.setdefault(x["gun"], {"toplam_dk": 0.0, "ogrenme_metin_dk": 0.0, "yonetim_dk": 0.0, "ders_dk": 0.0,
                                    "ogrenme_ders_dk": 0.0, "ogretici_dk": 0.0})
        g["toplam_dk"] += x["dk"]
        g["ogrenme_metin_dk" if x["ogrenme"] else "yonetim_dk"] += x["dk"]
        g["ders_dk"] += x["ders_dk"]
        g["ogrenme_ders_dk"] += x["dk"] if x["ogrenme"] else x["ders_dk"]
        g["ogretici_dk"] += x["dk"] if x["ogretici"] else 0.0
    for gun in set(G) | set(lgun):
        g = G.setdefault(gun, {"toplam_dk": 0.0, "ogrenme_metin_dk": 0.0, "yonetim_dk": 0.0, "ders_dk": 0.0,
                               "ogrenme_ders_dk": 0.0, "ogretici_dk": 0.0})
        g["laptop_odak_dk"] = lgun.get(gun, 0.0)
        g["ogrenme_laptop_dk"] = lgun.get(gun, 0.0) * pay
        g["ogrenme_dk"] = g["ogrenme_metin_dk"] + g["ogrenme_laptop_dk"]
        g["ogrenme_ders_dk"] += g["ogrenme_laptop_dk"]
        g["yarim"] = int(gun in (yarim or set()))
    return {"parcalar": parcalar, "idx": idxler, "gunler": dict(sorted(G.items())), "laptop_ag": lag, "laptop_son": lson,
            "ogretici_ogrenme_payi": pay}


def hafta_gunleri(hafta: str) -> list[dt.date]:
    m = re.fullmatch(r"(\d{4})-W(\d{2})", hafta)
    if not m:
        raise ValueError(f"hafta biçimi YYYY-Www olmalı: {hafta!r}")
    pzt = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    return [pzt + dt.timedelta(days=k) for k in range(7)]


def hafta_ozeti(H: dict, hafta: str, dogrulama: dict | None = None, son_gun: str | None = None) -> dict:
    """Bir ISO hafta: saatler haftalık eşdeğer (veri olan tam gün sayısına bölünüp ×7; zihin/hakem ile aynı).
    Yarım (bitmemiş) gün sayılmaz. agent: öğrenme saatinin agent bazında dağılımı (haftalık eşdeğer)."""
    G = [d.isoformat() for d in hafta_gunleri(hafta)]
    gunler = H["gunler"]
    son = son_gun or max((g for g, v in gunler.items() if not v.get("yarim")), default=None)
    gg = [g for g in G if son and g <= son and not gunler.get(g, {}).get("yarim")]
    out = {"hafta": hafta, "gun": len(gg), "kismi": len(gg) < 7}
    if not gg:
        return out
    f = 7 / len(gg) / 60
    top = defaultdict(float)
    for g in gg:
        for k, v in gunler.get(g, {}).items():
            if k.endswith("_dk"):
                top[k] += v
    for k in ("toplam", "ogrenme", "ogrenme_metin", "ogrenme_laptop", "ders", "ogrenme_ders", "ogretici",
              "laptop_odak", "yonetim"):
        out[f"{k}_sa"] = round(top[f"{k}_dk"] * f, 2)
    payda = top["toplam_dk"] + top["laptop_odak_dk"]
    out["ogrenme_ders_pay"] = round(top["ogrenme_ders_dk"] / payda, 3) if payda else None
    out["ogrenme_45_gun"] = round(sum(1 for g in gg if gunler.get(g, {}).get("ogrenme_ders_dk", 0) >= 45)
                                  * 7 / len(gg), 2)
    a = aralik(top["ogrenme_metin_dk"] * f, top["yonetim_dk"] * f, dogrulama or {})
    if a:   # sınıflayıcı hatasına göre düzeltilmiş tahmin ve %90 aralık (laptop tahmini olduğu gibi eklenir)
        lap = top["ogrenme_laptop_dk"] * f
        out["ogrenme_duzeltilmis_sa"], out["ci90_alt_sa"], out["ci90_ust_sa"] = (round(x + lap, 2) for x in a)
    ag = defaultdict(float)
    gs = set(gg)
    for x in H["parcalar"]:
        if x["gun"] in gs and x["ogrenme"]:
            ag[x["agent"]] += x["dk"]
    for g in gg:
        for k, v in H.get("laptop_ag", {}).get(g, {}).items():
            ag[k] += v * H.get("ogretici_ogrenme_payi", 0.0)
    out["agent_sa"] = {k: round(v * f, 2) for k, v in sorted(ag.items(), key=lambda x: -x[1]) if v * f >= 0.05}
    return out


# ------------------------------------------------------------------------------------------- okuma API (hakem, site)
def gunluk_oku(p: Path | None = None) -> dict[str, dict]:
    """processed/ogrenme/gunluk.tsv → gün → {sütun: float}. Yoksa {}."""
    out = {}
    for r in _tsv(p or cikti_dir() / "gunluk.tsv"):
        out[r["gun"]] = {k: float(v) for k, v in r.items() if k != "gun" and v not in ("", None)}
    return out


def ozet_oku(p: Path | None = None) -> dict:
    """processed/ogrenme/ozet.json (cfv-site hedef çubukları buradan): {"haftalar": {hafta: {...}}, "hedef": ...}."""
    try:
        return json.loads((p or cikti_dir() / "ozet.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------------------------------- yazma / CLI
def _yaz(p: Path, text: str) -> None:
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


PARCA_SUTUN = ("id", "gun", "bas", "agent", "kok", "ogretici", "prompt", "dk", "ders_dk", "kural", "emb", "skor",
               "sinif")
GUN_SUTUN = ("toplam_dk", "ogrenme_dk", "ogrenme_metin_dk", "ogrenme_laptop_dk", "yonetim_dk", "ders_dk",
             "ogrenme_ders_dk", "ogretici_dk", "laptop_odak_dk", "yarim")


def _f(v, nd=2) -> str:
    return "" if v is None else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))


def tablolar(H: dict) -> tuple[str, str]:
    L = ["\t".join(PARCA_SUTUN)]
    for x in H["parcalar"]:
        x = {**x, "sinif": "ogrenme" if x["ogrenme"] else "yonetim"}
        L.append("\t".join(_f(x.get(k)) for k in PARCA_SUTUN))
    G = ["\t".join(("gun",) + GUN_SUTUN)]
    for g, v in H["gunler"].items():
        G.append("\t".join([g] + [_f(v.get(k, 0.0)) for k in GUN_SUTUN]))
    return "\n".join(L) + "\n", "\n".join(G) + "\n"


def yarim_gunler(zdir: Path) -> set[str]:
    return {r["tarih"] for r in _tsv(zdir / "gunluk.tsv") if "yarım" in (r.get("not") or "")}


def hedef_oku() -> dict | None:
    try:
        d = json.loads((db.data_dir() / "config" / "hedefler.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for h in (d.get("hedefler", []) if isinstance(d, dict) else d):
        if h.get("olcu") == "ogrenme_sa":
            return {k: h.get(k) for k in ("ad", "taban", "hedef", "birim")}
    return None


def _model(P: list[dict], cfg: dict, embed: bool) -> tuple[list[float] | None, dict, dict[str, int]]:
    etiket = etiket_oku()
    if not embed:
        return None, {"kaynak": "yalnız kural (embedding yok)"}, etiket
    X = vektorler(P, cikti_dir() / ".vektor")
    p, bilgi = tur_olasilik(P, X, etiket, cfg.get("ayrik_hafta"))
    return p, bilgi, etiket


ONCUL_ADAY = (0.0, 0.25, 0.5, 0.75, 1.0)


def oncul_sec(P: list[dict], pemb: list[float], cv: dict[int, float], agac: Agac, etiket: dict[str, int],
              ayrik: str | None) -> tuple[float, dict]:
    """Öğreten agent öncülünü EĞİTİM parçalarında seç (etiketli turlarda çapraz katlamalı p; ayrık hafta hariç):
    parça doğruluğu en yüksek aday, eşitlikte küçük olan."""
    p = list(pemb)
    for i, v in cv.items():
        p[i] = v
    sonuc = {}
    for c in ONCUL_ADAY:
        k = n = 0
        for idx in parcala(P):
            r0 = P[idx[0]]
            if iso_hafta(r0["gun"]) == ayrik:
                continue
            et = [(KISA_AGIRLIK if kisa_mi(P[i]) else 1.0, etiket[tur_anahtari(P[i])]) for i in idx
                  if tur_anahtari(P[i]) in etiket]
            if not et:
                continue
            y = sum(w * v for w, v in et) / sum(w for w, _ in et) > .5
            s = parca_sinifla(P, idx, p, c if agac.ogretici(r0["agent"]) else 0.0)
            n += 1
            k += s["ogrenme"] == y
        sonuc[c] = round(k / n, 3) if n else 0.0
    return max(ONCUL_ADAY, key=lambda c: (sonuc[c], -c)), sonuc


def sinifla_main(a) -> int:
    cfg = config_oku()
    zdir = zihin_dir()
    P = promptlar()
    agac = Agac.yukle(cfg, zdir)
    pemb, model, etiket = _model(P, cfg, a.embed)
    cv = model.pop("_cv", {})
    if cfg["oncul"] == "oto":
        cfg["oncul"], model["oncul_secim"] = oncul_sec(P, pemb, cv, agac, etiket, cfg["ayrik_hafta"]) if pemb \
            else (ONCUL, {})
    model["oncul"] = float(cfg["oncul"])
    H = hesapla(P, agac, cfg, pemb, laptop_odak(agac), yarim_gunler(zdir))
    dog = ayrik_degerlendir(P, pemb, H["parcalar"], H["idx"], etiket, cfg.get("ayrik_hafta"))
    son = max((g for g, v in H["gunler"].items() if not v.get("yarim") and v.get("toplam_dk")), default=None)
    haftalar = sorted({iso_hafta(g) for g in H["gunler"]})
    oz = {"surum": SURUM, "uretildi": dt.datetime.now(DEFAULT_TZ).isoformat(timespec="seconds"),
          "yontem": "konuşma tarzı sınıflaması: tur düzeyi " + ("bge-m3 + ucuz özellikler, lojistik regresyon"
                                                               if pemb else "kural") +
                    "; 30 dk parça düzeyinde toplama; öğreten agent öncülü",
          "model": model, "son_gun": son, "laptop_son": H["laptop_son"],
          "ogretici_ogrenme_payi": round(H["ogretici_ogrenme_payi"], 3), "dogrulama": dog, "hedef": hedef_oku(),
          "haftalar": {h: hafta_ozeti(H, h, dog, son) for h in haftalar}}
    pt, gt = tablolar(H)
    if a.dry_run:
        print(json.dumps({k: v for k, v in oz.items() if k != "haftalar"}, ensure_ascii=False, indent=1))
        for h in haftalar[-6:]:
            print(json.dumps(oz["haftalar"][h], ensure_ascii=False))
        return 0
    d = cikti_dir()
    _yaz(d / "parcalar.tsv", pt)
    _yaz(d / "gunluk.tsv", gt)
    _yaz(d / "ozet.json", json.dumps(oz, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({"parca": len(H["parcalar"]), "son_gun": son, "model": model, "dogrulama": dog},
                     ensure_ascii=False))
    return 0


def ornek_main(a) -> int:
    """El etiketi için örnek: --hafta verilirse o haftanın parçaları, model tahminine göre tabakalı (yarı öğrenme,
    yarı yönetme). Her tur anahtarıyla EKRANA basılır (dosyaya yazılmaz); etiket config/ogrenme-etiket.tsv'ye."""
    cfg = config_oku()
    P = promptlar()
    agac = Agac.yukle(cfg)
    pemb, _, etiket = _model(P, cfg, a.embed)
    if cfg["oncul"] == "oto":
        cfg["oncul"] = ONCUL
    H = hesapla(P, agac, cfg, pemb)
    rnd = random.Random(a.tohum)
    sec = [(x, idx) for x, idx in zip(H["parcalar"], H["idx"])
           if (not a.hafta or iso_hafta(x["gun"]) == a.hafta) and x["dk"] >= 2
           and not any(tur_anahtari(P[i]) in etiket for i in idx)]
    og = [z for z in sec if z[0]["ogrenme"]]
    yo = [z for z in sec if not z[0]["ogrenme"]]
    sec = rnd.sample(og, min(len(og), a.n // 2)) + rnd.sample(yo, min(len(yo), a.n - a.n // 2))
    rnd.shuffle(sec)
    for x, idx in sec:
        print(f"## {x['gun']} {x['agent']} {x['dk']:.0f} dk")
        for i in idx[:6]:
            print(f"{tur_anahtari(P[i])} | " + re.sub(r"\s+", " ", P[i]["metin"])[:220])
    return 0


def hafta_main(a) -> int:
    oz = ozet_oku()
    h = (oz.get("haftalar") or {}).get(a.hafta) if a.hafta else oz
    print(json.dumps(h, ensure_ascii=False, indent=1))
    return 0 if h else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sp = ap.add_subparsers(dest="komut", required=True)
    s = sp.add_parser("sinifla")
    s.add_argument("--embed", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    o = sp.add_parser("ornek")
    o.add_argument("--n", type=int, default=40)
    o.add_argument("--tohum", type=int, default=7)
    o.add_argument("--hafta")
    o.add_argument("--embed", action="store_true")
    h = sp.add_parser("hafta")
    h.add_argument("--hafta")
    a = ap.parse_args(argv)
    return {"sinifla": sinifla_main, "ornek": ornek_main, "hafta": hafta_main}[a.komut](a)


if __name__ == "__main__":
    sys.exit(main())
