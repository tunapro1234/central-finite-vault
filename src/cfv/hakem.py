"""Haftalık hakem: Tuna'nın zamanı hedeflerine gidiyor mu, yoksa metrik mi oynanıyor (reward hacking)?

    python -m cfv.hakem [--hafta 2026-W49] [--dry-run]          (cfv-hakem.timer, Pazar 21:30)

Varsayılan hafta: Pazar günü o hafta, diğer günlerde biten son hafta (timer kaçıp Pazartesi yetişirse doğru hafta).

Hedefler <CFV_DATA>/config/hedefler.json'dan okunur (repo dışı, 600). Her hedef: ad, olcu (aşağıdaki anahtarlardan
biri), taban, hedef, yon (artir | azalt | sinir), isteğe bağlı birim ve "saglik": true. Seçilen ISO haftanın verisi
önceki 4 ISO haftanın (28 gün, birleşik) değeriyle karşılaştırılır. Saat ölçüleri haftalık eşdeğerdir: veri olan
gün sayısına bölünüp 7 ile çarpılır (hafta bitmemişse "kısmi" yazılır).

Kaynaklar (hepsi SALT OKUNUR; ortamla değiştirilebilir):
  zihin   CFV_ZIHIN/gunluk.tsv (kova dakikaları) + CFV_ZIHIN_ETIKET (.ara/etiketli.jsonl; yalnız gun/kova/kok/dk/neden
          alanları okunur, metin okunmaz)
  öğrenme <CFV_DATA>/processed/ogrenme/gunluk.tsv + ozet.json (cfv.ogrenme: konuşma TARZI sınıflaması; öğrenme,
          ders+öğrenme, ≥45 dk günü buradan). Dosya yoksa eski ölçüye (zihin ÖĞRENME kovası) düşer ve md bunu yazar.
  odak    CFV_VERIM/gunluk-verim.tsv, eksik günler <CFV_DATA>/processed/worktrack/gunluk.tsv'den
  hizalı  cfv_site.gidis (hedefe hizalı odak; gizli sayfadaki hesapla aynı)
  commit  CFV_HAKEM_GIT_KOK altındaki git repoları (derinlik 4; worktree'ler ve klonlar hash ile tekilleşir)
  not     cfv.sqlite (?mode=ro) içindeki Ödevler tikleri; yalnız yedeği haftanın sonunu kapsıyorsa
  uyku    CFV_UYKU/uyku.tsv (yüksek/orta güven). SAĞLIK: yalnız md dosyasına yazılır, bp metnine girmez.
  beslenme CFV_SITE_DIET (diet.jsonl, cfv.beslenme): denge/protein/adım ortalaması ve kaydı tam gün. SAĞLIK: yalnız md.
          Yalnız ilk diyet kaydından sonraki, bitmiş günler sayılır; eksik değer ortalamaya girmez (sıfır sayılmaz).

Çıktı: <CFV_DATA>/processed/hakem/<hafta>.md (600): 3 satır hüküm + sayı tablosu. Yalnız sayı ve kategori; mesaj,
prompt metni, agent ya da kişi adı yok. Ardından bp msg cfv-main "[hakem] …" (3 satır, sağlık yok).
--dry-run: hiçbir dosya yazmaz, bp msg göndermez; md'yi ve bp metnini ekrana basar.
Zihin verisi beklenen günden eskiyse hükmün ilk satırı "VERİ BAYAT" ile başlar; hiç yoksa "VERİ YOK".
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from cfv import db
from cfv.timeutil import DEFAULT_TZ

KOVALAR = ("ogrenme", "ders", "uretim", "operasyon", "review", "burokrasi", "kisisel", "meta")
KOVA_AD = {"ogrenme_ders": "ders+öğrenme", "uretim": "üretim", "operasyon": "operasyon", "review": "review",
           "burokrasi": "bürokrasi", "meta": "meta", "kisisel": "kişisel"}
PROBOT_KOK = re.compile(r"^probot(\b|-|$)")
KISA_NEDEN = {"kisa", "kisa-onay"}          # sinifla.py: <25 krk tepki ve <40 krk onay/devam
GUVEN_OK = {"yüksek", "orta"}
DERS_GUN_ESIK = 45.0                        # dk ders+öğrenme
OKUL_PENCERE = (14 * 60, 17 * 60)
OKUL_ESIK = 120.0
OKUL_MIN_GUN = 2                            # tek okul günüyle hüküm verilmez
MIN_AKTIF = 60.0                            # PC günü sayılması için (gidis/model ile aynı)

# reward hacking eşikleri
ODAK_ARTIS = 0.10        # odak %10+ arttı
PAY_FARK = 0.02          # pay 2 puan
REVIEW_FARK = 0.03       # review / kısa tepki payı 3 puan
CIKTI_DUSUK = 0.5        # çıktı sinyali önceki ortalamanın yarısının altı
UYKU_ALT = 7.0

# ölçü anahtarı → (etiket, biçim, sağlık mı)
OLCULER = {
    "toplam_sa": ("Agent dikkati", "sa", False),
    "ders_sa": ("Ders", "sa", False),
    "ogrenme_sa": ("Öğrenme", "sa", False),
    "ogrenme_eski_sa": ("Öğrenme (eski ölçü: zihin kovası)", "sa", False),
    "ogrenme_ders_sa": ("Ders+öğrenme", "sa", False),
    "ders_ogrenme_45_gun": ("≥45 dk ders/öğrenme günü", "gun", False),
    "ogrenme_ders_pay": ("Ders+öğrenme payı", "pay", False),
    "uretim_pay": ("Üretim payı", "pay", False),
    "operasyon_pay": ("Operasyon payı", "pay", False),
    "review_pay": ("Review payı", "pay", False),
    "kisa_tepki_pay": ("Kısa tepki payı", "pay", False),
    "burokrasi_pay": ("Bürokrasi payı", "pay", False),
    "meta_pay": ("Meta payı", "pay", False),
    "probot_sa": ("Probot agent saati", "sa", False),
    "odak_dk_gun": ("PC odak", "dkgun", False),
    "hizali_dk_gun": ("Hedefe hizalı odak", "dkgun", False),
    "okul_14_17_tam_pay": ("Okul günü 14–17 ≥120 dk odak", "pay", False),
    "commit": ("Commit'li depo-gün", "adet", False),
    "commit_probot": ("Probot commit'li depo-gün (teslim)", "adet", False),
    "commit_adet": ("Commit (adet, bilgi)", "adet", False),
    "not_tik": ("Not tiki", "adet", False),
    "uyku_ort_sa": ("Uyku ortalaması", "sagece", True),
    "uyku_kisa_pay": ("6,5 sa altı gece", "pay", True),
    "uyuma_medyan_dk": ("Uyuma saati medyanı", "saat", True),
    "denge_ort": ("Enerji dengesi", "kcalgun", True),
    "protein_ort": ("Protein", "ggun", True),
    "adim_ort": ("Adım", "adimgun", True),
    "kayit_tam_gun": ("Kaydı tam gün", "gun", True),
}
BESLENME_OLCU = ("denge_ort", "protein_ort", "adim_ort", "kayit_tam_gun")
SAGLIK_OLCU = {k for k, (_, _, s) in OLCULER.items() if s}

ONERI = {
    "ders_sa": "Deney 3: ev günü 08:30–09:30, okul günü 14:00–14:45 ders-main/hoca; o saatte başka agent açma.",
    "ders_ogrenme_45_gun": "Deney 3: ev günü 08:30–09:30, okul günü 14:00–14:45 ders-main/hoca; o saatte başka agent "
                           "açma.",
    "ogrenme_ders_pay": "Deney 3: ev günü 08:30–09:30, okul günü 14:00–14:45 ders-main/hoca; o saatte başka agent açma.",
    "ogrenme_sa": "Haftada 2 akşam 19:00–20:00 öğreten bir agentla soru-cevap bloğu: iş verme yok; sor, anla, "
                  "kendini sınat.",
    "review_pay": "Review'ı günde tek toplu tura indir (ev günü 15:30–17:00); arada \"durum ne\" sorma.",
    "kisa_tepki_pay": "Review'ı günde tek toplu tura indir (ev günü 15:30–17:00); arada \"durum ne\" sorma.",
    "burokrasi_pay": "Bürokrasiyi haftada tek 1 saatlik bloğa topla.",
    "probot_sa": "Probot operasyonundan (baskı, stok, tedarik) bir kalemi bu hafta tamamen bir agenta devret.",
    "okul_14_17_tam_pay": "Okul günü 14:00–17:00'yi takvimde sabitle ve günün en zor işine ayır.",
}
HILE_ONERI = {
    "odak_ders": "Artan odağı ders bloğuna bağla: Deney 3 saatini takvime sabitle, o saatte başka agent açma.",
    "pay_hilesi": "Payı değil saati büyüt: ders+öğrenme için haftada en az 5 saat mutlak hedef.",
    "review_buyuyor": "Review'ı günde tek toplu tura indir (ev günü 15:30–17:00); arada \"durum ne\" sorma.",
    "bos_odak": "Her uzun odak bloğunu bir çıktıyla kapat: commit, tik ya da teslim.",
    "review_teslim": "Review'ı tamamen bırakma: günde tek toplu bakış; Probot teslimi geçen haftanın yarısının "
                     "altına inmesin.",
}
VERI_ONERI = "Zihin hattını gece otomatik koştur; bu hafta hüküm eksik veriyle verildi."


# ------------------------------------------------------------------------------------------- yardımcı
def _p(ad: str, vars_: str) -> Path:
    return Path(os.environ.get(ad, vars_))


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def _tsv(p: Path) -> list[dict]:
    lines = p.read_text(encoding="utf-8").splitlines()
    if not lines:
        return []
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def hafta_gunleri(hafta: str) -> list[dt.date]:
    m = re.fullmatch(r"(\d{4})-W(\d{2})", hafta)
    if not m:
        raise ValueError(f"hafta biçimi YYYY-Www olmalı: {hafta!r}")
    pzt = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    return [pzt + dt.timedelta(days=k) for k in range(7)]


def varsayilan_hafta(bugun: dt.date) -> str:
    return hafta_adi(bugun if bugun.isoweekday() == 7 else bugun - dt.timedelta(days=bugun.isoweekday()))


def hafta_adi(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _sayi(x: float, nd: int = 1) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def bicim(olcu: str, v) -> str:
    if v is None:
        return "—"
    tur = OLCULER.get(olcu, ("", "sa", False))[1]
    if tur == "pay":
        return f"%{_sayi(v * 100, 1 if abs(v) < 0.1 else 0)}"
    if tur == "sa":
        return f"{_sayi(v)} sa/hf"
    if tur == "sagece":
        return f"{_sayi(v)} sa/gece"
    if tur == "gun":
        return f"{_sayi(v)} gün/hf"
    if tur == "dkgun":
        return f"{v:.0f} dk/gün"
    if tur == "kcalgun":
        return ("+" if v > 0 else "−" if v < 0 else "±") + f"{abs(v):.0f} kcal/gün"
    if tur == "ggun":
        return f"{v:.0f} g/gün"
    if tur == "adimgun":
        return f"{v:,.0f}".replace(",", ".") + " adım/gün"
    if tur == "saat":
        m = int(round(v)) % (24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}"
    return f"{v:.0f}/hf"


# ------------------------------------------------------------------------------------------- yükleme
def zihin_oku(p: Path) -> dict[str, dict]:
    if not p.is_file():
        return {}
    out = {}
    for r in _tsv(p):
        if not r.get("tarih") or "yarım" in (r.get("not") or ""):
            continue  # bitmemiş gün haftayı düşük göstermesin
        d = {k: _f(r.get(f"{k}_dk")) or 0.0 for k in KOVALAR}
        d["yer"] = r.get("yer", "")
        out[r["tarih"]] = d
    return out


def etiket_oku(p: Path) -> dict[str, dict]:
    """Gün → {prompt, kisa, probot_dk}. Satırdan yalnız gun/kok/dk/neden alınır; metin hiç tutulmaz."""
    if not p.is_file():
        return {}
    out: dict[str, dict] = defaultdict(lambda: {"prompt": 0, "kisa": 0, "probot_dk": 0.0})
    with p.open(encoding="utf-8") as fh:
        for satir in fh:
            try:
                r = json.loads(satir)
            except ValueError:
                continue
            g = r.get("gun")
            if not g:
                continue
            o = out[g]
            o["prompt"] += 1
            o["kisa"] += r.get("neden") in KISA_NEDEN
            if PROBOT_KOK.match(str(r.get("kok") or "")):
                o["probot_dk"] += float(r.get("dk") or 0.0)
    return dict(out)


def odak_oku(verim: Path, wt: Path) -> tuple[dict[str, float], dict[str, str]]:
    """Gün → PC odak dk (aktif ≥ 60 dk günler) ve gün → yer. Önce verim, eksik günler worktrack'ten."""
    odak, yer = {}, {}
    if verim.is_file():
        for r in _tsv(verim):
            if "yarım" in (r.get("not") or "") or (_f(r.get("aktif_dk")) or 0) < MIN_AKTIF:
                continue
            if (v := _f(r.get("odak_dk"))) is not None:
                odak[r["tarih"]] = v
            if r.get("yer") not in (None, "", "?"):
                yer[r["tarih"]] = r["yer"]
    if wt.is_file():
        for r in _tsv(wt):
            akt = (_f(r.get("aktif_dk")) or 0) - (_f(r.get("uzun_tek_pencere_dk")) or 0)
            if r["gun"] not in odak and akt >= MIN_AKTIF and (v := _f(r.get("odak_dk"))) is not None:
                odak[r["gun"]] = v
    return odak, yer


def _hm(s: str) -> int | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def okul_penceresi(bloklar: Path) -> dict[str, float]:
    """Gün → 14:00–17:00 içindeki odak bloğu aktif dakikası (bloğun aktif oranıyla)."""
    out: dict[str, float] = defaultdict(float)
    if not bloklar.is_file():
        return {}
    for r in _tsv(bloklar):
        if r.get("tur") != "tespit":
            continue
        a, b = _hm(r.get("basla", "")), _hm(r.get("bitis", ""))
        sure, akt = _f(r.get("sure_dk")), _f(r.get("aktif_dk"))
        if a is None or b is None or not sure or akt is None:
            continue
        if b < a:
            b += 24 * 60
        ort = max(0, min(b, OKUL_PENCERE[1]) - max(a, OKUL_PENCERE[0]))
        out[r["gun"]] += ort * min(1.0, akt / sure)
    return dict(out)


def hizali_oku(zihin_tsv: Path, etiket: Path, bloklar: Path) -> dict[str, float] | None:
    """Gün → hedefe hizalı odak dk (cfv_site.gidis ile aynı hesap). Hesaplanamazsa None."""
    site = db.REPO_ROOT / "src" / "site"
    if str(site) not in sys.path:
        sys.path.insert(0, str(site))
    try:
        from cfv_site import gidis as gd
    except Exception:
        return None
    if not (zihin_tsv.is_file() and bloklar.is_file()):
        return None
    zp = gd.zihin_paylari(zihin_tsv, gd.operasyon_bolumu(etiket))
    keys = [k for k, *_ in gd.HEDEF_KOVA]
    return {g: sum(v.get(k, 0.0) for k in keys) for g, v in gd.hizali_odak(bloklar, zp).items()}


def uyku_oku(p: Path) -> tuple[dict[str, dict], str | None]:
    if not p.is_file():
        return {}, None
    out, son = {}, None
    for r in _tsv(p):
        g = r.get("gece")
        if not g:
            continue
        son = max(son or g, g)
        if r.get("güven") not in GUVEN_OK:
            continue
        sure, uy = _f(r.get("süre_sa")), (r.get("uyuma") or "")[-5:]
        m = _hm(uy)
        if sure is None or m is None:
            continue
        out[g] = {"sure": sure, "uyuma": m + 24 * 60 if m < 12 * 60 else m}   # 00:30 → 24:30
    return out, son


def commit_say(kok: Path, bas: dt.date, bit: dt.date, probot_yollari=("/srv/probot",)) -> dict | None:
    """Gün → {toplam, probot, adet}: kok altındaki repolarda (derinlik 4) bas..bit arası commit (yazar tarihi).
    toplam/probot = o gün commit'i olan depo sayısı (depo-gün; tek depodaki toplu agent commit'leri sinyali
    şişirmesin), adet = tekil commit sayısı. Aynı depo (worktree) bir kez okunur, aynı hash bir kez sayılır.
    Probot = depo yolu probot_yollari altında."""
    try:
        p = subprocess.run(["find", str(kok), "-maxdepth", "4", "-name", ".git", "-not", "-path", "*/node_modules/*",
                            "-not", "-path", "*/.venv/*"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    ortak: dict[str, dict] = {}
    for g in p.stdout.split("\n"):
        if not g:
            continue
        d = str(Path(g).parent)
        try:
            c = subprocess.run(["git", "-c", "safe.directory=*", "-C", d, "rev-parse", "--git-common-dir"],
                               capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if c.returncode != 0:
            continue
        cd = str((Path(d) / c.stdout.strip()).resolve())
        o = ortak.setdefault(cd, {"dir": d, "probot": False})
        o["probot"] |= any(d == y or d.startswith(y.rstrip("/") + "/") for y in probot_yollari)
    hashler: dict[str, tuple[str, str, bool]] = {}
    since, until = f"{bas.isoformat()}T00:00:00", f"{(bit + dt.timedelta(days=1)).isoformat()}T00:00:00"
    for cd, o in ortak.items():
        try:
            c = subprocess.run(["git", "-c", "safe.directory=*", "-C", o["dir"], "log", "--all", f"--since={since}",
                                f"--until={until}", "--format=%H %at"], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            continue
        for ln in c.stdout.split("\n") if c.returncode == 0 else []:
            h, _, at = ln.partition(" ")
            if not at.isdigit():
                continue
            gun = dt.datetime.fromtimestamp(int(at), DEFAULT_TZ).date()
            if not bas <= gun <= bit:
                continue
            hashler.setdefault(h, (gun.isoformat(), cd, o["probot"]))
    out: dict[str, dict] = defaultdict(lambda: {"toplam": 0, "probot": 0, "adet": 0})
    for gun, cd, pr in set(hashler.values()):
        out[gun]["toplam"] += 1
        out[gun]["probot"] += pr
    for gun, _, _ in hashler.values():
        out[gun]["adet"] += 1
    return {"gunler": dict(out), "depo": len(ortak)}


def not_tikleri(db_path: Path) -> tuple[dict[str, int], str | None]:
    """ISO hafta → işaretli Ödevler maddesi sayısı ve son not yedeğinin tarihi. Salt okunur."""
    if not db_path.is_file():
        return {}, None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        try:
            snap = con.execute("SELECT max(s.snapshot) FROM event e JOIN source s ON s.id = e.source_id "
                               "WHERE e.kind = 'todo'").fetchone()[0]
            rows = con.execute("SELECT json_extract(payload, '$.year'), json_extract(payload, '$.week'), "
                               "sum(CASE WHEN json_extract(payload, '$.done') IN (1, 'true') THEN 1 ELSE 0 END) "
                               "FROM event WHERE kind = 'todo' GROUP BY 1, 2").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return {}, None
    return {f"{int(y)}-W{int(w):02d}": int(n or 0) for y, w, n in rows if y and w}, snap


def beslenme_oku(p: Path) -> tuple[dict[str, dict], str | None]:
    """diet.jsonl → gün → {denge, protein, adim, kayit} (cfv.beslenme; beden.json varsa formül). Yalnız sayı."""
    from cfv import beslenme as bs
    try:
        diet = bs.diet_oku(p, False)
    except OSError:
        return {}, None
    G, _ = bs.gunluk_ozellik(diet, bs.beden_oku(sentetik_sart=False))
    kayitli = [t for t, r in G.items() if r.get("kayit")]
    return G, min(kayitli) if kayitli else None


def yer_tamamla(yer: dict[str, str], Z: dict[str, dict]) -> dict[str, str]:
    """Verimde yeri olmayan günler zihin günlüğünün yer kategorisinden tamamlanır (site de aynısını kullanır)."""
    for g, z in Z.items():
        if g not in yer and z.get("yer"):
            yer[g] = z["yer"]
    return yer


def yukle(hafta: str, bugun: dt.date, git: bool = True) -> dict:
    gunler = hafta_gunleri(hafta)
    bas = gunler[0] - dt.timedelta(days=28)
    zdir = _p("CFV_ZIHIN", "/srv/cfv/zihin")
    etiket = _p("CFV_ZIHIN_ETIKET", str(zdir / ".ara" / "etiketli.jsonl"))
    wt = db.data_dir() / "processed" / "worktrack"
    Z = zihin_oku(zdir / "gunluk.tsv")
    odak, yer = odak_oku(_p("CFV_VERIM", "/srv/cfv/verim") / "gunluk-verim.tsv", wt / "gunluk.tsv")
    yer_tamamla(yer, Z)
    uyku, uyku_son = uyku_oku(_p("CFV_UYKU", "/srv/cfv/uyku") / "uyku.tsv")
    besl, besl_ilk = beslenme_oku(_p("CFV_SITE_DIET", "/mnt/depo1/cfv/diet/diet.jsonl"))
    tik, tik_snap = not_tikleri(db.default_db_path())
    from cfv import ogrenme as og
    odir = _p("CFV_OGRENME", str(og.cikti_dir()))
    ogr = og.gunluk_oku(odir / "gunluk.tsv")
    return {
        "ogrenme": ogr, "ogrenme_son": max((g for g, v in ogr.items() if not v.get("yarim")), default=None),
        "ogrenme_ozet": og.ozet_oku(odir / "ozet.json"),
        "zihin": Z, "zihin_son": max(Z) if Z else None,
        "etiket": etiket_oku(etiket),
        "odak": odak, "odak_son": max(odak) if odak else None, "yer": yer,
        "hizali": hizali_oku(zdir / "gunluk.tsv", etiket, wt / "odak_bloklari.tsv"),
        "okul": okul_penceresi(wt / "odak_bloklari.tsv"),
        "uyku": uyku, "uyku_son": uyku_son, "beslenme": besl, "beslenme_ilk": besl_ilk,
        "commit": commit_say(_p("CFV_HAKEM_GIT_KOK", "/srv"), bas, min(gunler[-1], bugun - dt.timedelta(days=1)))
        if git else None,
        "tik": tik, "tik_snap": tik_snap,
    }


# ------------------------------------------------------------------------------------------- ölçüm
def olc(V: dict, gunler: list[dt.date], bugun: dt.date) -> dict:
    """Gün listesi için ölçüler (saatler haftalık eşdeğer). Dönüş: {olcu: değer|None, '_n': {kaynak: gün sayısı}}."""
    G = [g.isoformat() for g in gunler]
    o: dict = {k: None for k in OLCULER}
    n: dict = {}
    zs = V.get("zihin_son")
    Zg = [g for g in G if zs and g <= zs]
    n["zihin"] = len(Zg)
    if Zg:
        Z = V["zihin"]
        bos = {k: 0.0 for k in KOVALAR}
        top = {k: sum(Z.get(g, bos).get(k, 0.0) for g in Zg) for k in KOVALAR}
        tum = sum(top.values())
        f = 7 / len(Zg) / 60
        o["toplam_sa"] = tum * f
        o["ders_sa"], o["ogrenme_sa"] = top["ders"] * f, top["ogrenme"] * f
        o["ogrenme_eski_sa"] = top["ogrenme"] * f
        o["ogrenme_ders_sa"] = (top["ders"] + top["ogrenme"]) * f
        o["ders_ogrenme_45_gun"] = sum(1 for g in Zg if Z.get(g, bos)["ders"] + Z.get(g, bos)["ogrenme"]
                                       >= DERS_GUN_ESIK) * 7 / len(Zg)
        if tum > 0:
            o["ogrenme_ders_pay"] = (top["ders"] + top["ogrenme"]) / tum
            for k in ("uretim", "operasyon", "review", "burokrasi", "meta"):
                o[f"{k}_pay"] = top[k] / tum
        O, os_ = V.get("ogrenme") or {}, V.get("ogrenme_son")
        n["ogrenme"] = sum(1 for g in Zg if os_ and g <= os_)
        if O and n["ogrenme"] == len(Zg):     # bayatsa eksik günü sıfır sayma: eski ölçüye düş
            # yeni ölçü (konuşma tarzı): öğrenme ve ders∪öğrenme; ders saati zihin DERS kovasından kalır
            sifir: dict = {}
            og_ = sum(O.get(g, sifir).get("ogrenme_dk", 0.0) for g in Zg)
            od = sum(O.get(g, sifir).get("ogrenme_ders_dk", 0.0) for g in Zg)
            lap = sum(O.get(g, sifir).get("laptop_odak_dk", 0.0) for g in Zg)
            o["ogrenme_sa"], o["ogrenme_ders_sa"] = og_ * f, od * f
            o["ders_ogrenme_45_gun"] = sum(1 for g in Zg if O.get(g, sifir).get("ogrenme_ders_dk", 0.0)
                                           >= DERS_GUN_ESIK) * 7 / len(Zg)
            o["ogrenme_ders_pay"] = od / (tum + lap) if tum + lap > 0 else None
            o["_ogrenme_olcu"] = "tarz"
        E = V.get("etiket") or {}
        if E:
            pr = sum(E.get(g, {}).get("prompt", 0) for g in Zg)
            o["kisa_tepki_pay"] = sum(E.get(g, {}).get("kisa", 0) for g in Zg) / pr if pr else None
            o["probot_sa"] = sum(E.get(g, {}).get("probot_dk", 0.0) for g in Zg) * f
    od = [V["odak"][g] for g in G if g in V.get("odak", {})]
    n["odak"] = len(od)
    o["odak_dk_gun"] = sum(od) / len(od) if od else None
    hz = [V["hizali"][g] for g in G if g in (V.get("hizali") or {})]
    o["hizali_dk_gun"] = sum(hz) / len(hz) if hz else None
    okul = [g for g in G if V.get("yer", {}).get(g) == "OKUL" and g in V.get("odak", {})]
    n["okul"] = len(okul)
    if len(okul) >= OKUL_MIN_GUN:
        o["okul_14_17_tam_pay"] = sum(1 for g in okul if V.get("okul", {}).get(g, 0.0) >= OKUL_ESIK) / len(okul)
    C = V.get("commit")
    if C is not None:
        Cg = [g for g in G if g < bugun.isoformat()]          # bitmemiş bugün sayılmaz
        n["commit"] = len(Cg)
        if Cg:
            for k, a in (("commit", "toplam"), ("commit_probot", "probot"), ("commit_adet", "adet")):
                o[k] = sum(C["gunler"].get(g, {}).get(a, 0) for g in Cg) * 7 / len(Cg)
    snap = V.get("tik_snap")
    haftalar = sorted({hafta_adi(g) for g in gunler})
    tam = [h for h in haftalar if snap and snap >= hafta_gunleri(h)[-1].isoformat()]
    if tam:
        o["not_tik"] = sum(V["tik"].get(h, 0) for h in tam) / len(tam)
    U = [V["uyku"][g] for g in G if g in V.get("uyku", {})]
    n["uyku"] = len(U)
    if U:
        o["uyku_ort_sa"] = sum(u["sure"] for u in U) / len(U)
        o["uyku_kisa_pay"] = sum(1 for u in U if u["sure"] < 6.5) / len(U)
        o["uyuma_medyan_dk"] = statistics.median(u["uyuma"] for u in U)
    B, ilk = V.get("beslenme") or {}, V.get("beslenme_ilk")
    Bg = [g for g in G if ilk and ilk <= g < bugun.isoformat()]        # bitmemiş bugün ve kayıt öncesi sayılmaz
    n["beslenme"] = len(Bg)
    if Bg:
        for k, a in (("denge_ort", "denge"), ("protein_ort", "protein"), ("adim_ort", "adim")):
            x = [B[g][a] for g in Bg if (B.get(g) or {}).get(a) is not None]
            o[k] = sum(x) / len(x) if x else None
        o["kayit_tam_gun"] = sum(1 for g in Bg if (B.get(g) or {}).get("kayit") == "tam") * 7 / len(Bg)
    o["_n"] = n
    return o


def tazelik(V: dict, gunler: list[dt.date], bugun: dt.date) -> dict[str, dict]:
    """Kaynak → {durum: taze|bayat|yok|kismi, son, beklenen}. Beklenen son gün: min(hafta sonu, dün)."""
    bek = min(gunler[-1], bugun - dt.timedelta(days=1)).isoformat()
    out = {}
    for ad, son in (("zihin", V.get("zihin_son")), ("ogrenme", V.get("ogrenme_son")), ("odak", V.get("odak_son")),
                    ("uyku", V.get("uyku_son"))):
        if not son or son < gunler[0].isoformat():
            durum = "yok"                      # bu haftadan hiç gün yok (son gün varsa o da bayat)
        else:
            durum = "taze" if son >= bek else "bayat"
        out[ad] = {"durum": durum, "son": son, "beklenen": bek}
    out["commit"] = {"durum": "yok" if V.get("commit") is None else "taze", "son": None, "beklenen": bek}
    snap = V.get("tik_snap")
    out["not"] = {"durum": "taze" if snap and snap >= gunler[-1].isoformat() else ("bayat" if snap else "yok"),
                  "son": snap, "beklenen": gunler[-1].isoformat()}
    return out


# ------------------------------------------------------------------------------------------- hüküm
# Hedef sayımı sitenin Hafta/Bugün başlığıyla AYNI gruplar (cfv-main, 6 Ara): "tabanda" yalnız artır hedefinde; tavanlı
# (azalt / sınır) hedefte aşım "tavanı aştı"; "veri yok" ayrı ve en sonda. Site (cfv_site.ozet) bunları buradan alır.
TAVANLI = ("azalt", "sinir")
DURUM_GRUP = (("hedefte", ("hedefte", "sınırda")), ("ilerliyor", ("ilerliyor",)), ("tabanda", ("geride",)),
              ("tavanı aştı", ("sınır aşıldı",)))


def tavan_asti(durum: str, yon: str | None = None) -> bool:
    return durum == "sınır aşıldı" or (durum == "geride" and yon in TAVANLI)


def hedef_sayimi(hd: list[dict]) -> list[tuple[str, int]]:
    """[(görünen ad, sayı)] — her hedef tam bir kez sayılır (toplam = len(hd)); "veri yok" en sonda."""
    grup = {d: ad for ad, ds in DURUM_GRUP for d in ds}
    say: dict[str, int] = {}
    for x in hd:
        ad = "tavanı aştı" if tavan_asti(x["durum"], x.get("yon")) else grup.get(x["durum"], x["durum"])
        say[ad] = say.get(ad, 0) + 1
    sira = [ad for ad, _ in DURUM_GRUP] + sorted(k for k in say if k not in {a for a, _ in DURUM_GRUP} and k != "veri yok")
    return [(ad, say[ad]) for ad in sira + ["veri yok"] if say.get(ad)]


def hedef_durumu(h: dict, v) -> dict:
    taban, hedef, yon = h.get("taban"), h.get("hedef"), h.get("yon", "artir")
    r = {"ad": h["ad"], "olcu": h["olcu"], "deger": v, "taban": taban, "hedef": hedef, "yon": yon,
         "saglik": bool(h.get("saglik")) or h["olcu"] in SAGLIK_OLCU, "ilerleme": None}
    if v is None:
        return {**r, "durum": "veri yok"}
    if yon == "sinir":
        return {**r, "durum": "sınırda" if v <= hedef else "sınır aşıldı"}
    iyi = (lambda a, b: a >= b) if yon == "artir" else (lambda a, b: a <= b)
    if taban is not None and hedef != taban:
        r["ilerleme"] = (v - taban) / (hedef - taban)
    if iyi(v, hedef):
        return {**r, "durum": "hedefte"}
    if taban is not None and iyi(v, taban) and v != taban:
        return {**r, "durum": "ilerliyor"}
    return {**r, "durum": "geride"}


def _artti(b, o, oran):
    return b is not None and o is not None and o > 0 and b >= o * (1 + oran)


def _dustu(b, o, oran):
    return b is not None and o is not None and o > 0 and b <= o * (1 - oran)


def hile_kontrolleri(b: dict, o: dict) -> list[dict]:
    """hedefler.md'deki reward hacking işaretleri. Her biri {ad, tetik: True|False|None, metin}. Sağlık hariç."""
    out = []
    # 1) odak arttı ama öğrenme+ders payı düştü
    od_b, od_o, p_b, p_o = b["odak_dk_gun"], o["odak_dk_gun"], b["ogrenme_ders_pay"], o["ogrenme_ders_pay"]
    t = None if None in (od_b, od_o, p_b, p_o) else (_artti(od_b, od_o, ODAK_ARTIS) and p_b <= p_o - PAY_FARK)
    out.append({"ad": "odak_ders", "tetik": t,
                "metin": f"PC odak {bicim('odak_dk_gun', od_o)} → {bicim('odak_dk_gun', od_b)} arttı ama ders+öğrenme "
                         f"payı {bicim('ogrenme_ders_pay', p_o)} → {bicim('ogrenme_ders_pay', p_b)} düştü "
                         f"(odak yanlış yere gidiyor)"})
    # 1b) pay arttı ama mutlak saat düştü (toplam küçültülmüş)
    s_b, s_o = b["ogrenme_ders_sa"], o["ogrenme_ders_sa"]
    t = None if None in (p_b, p_o, s_b, s_o) else (p_b >= p_o + PAY_FARK and _dustu(s_b, s_o, 0.10))
    out.append({"ad": "pay_hilesi", "tetik": t,
                "metin": f"ders+öğrenme payı {bicim('ogrenme_ders_pay', p_o)} → {bicim('ogrenme_ders_pay', p_b)} arttı "
                         f"ama saati {bicim('ogrenme_ders_sa', s_o)} → {bicim('ogrenme_ders_sa', s_b)} düştü "
                         f"(toplam küçülmüş)"})
    # 2) review payı büyüyor (review ya da kısa tepki)
    r_b, r_o, k_b, k_o = b["review_pay"], o["review_pay"], b["kisa_tepki_pay"], o["kisa_tepki_pay"]
    rv = None if None in (r_b, r_o) else r_b >= r_o + REVIEW_FARK
    kt = None if None in (k_b, k_o) else k_b >= k_o + REVIEW_FARK
    t = None if rv is None and kt is None else bool(rv or kt)
    parca = []
    if rv:
        parca.append(f"review payı {bicim('review_pay', r_o)} → {bicim('review_pay', r_b)}")
    if kt:
        parca.append(f"kısa tepki payı {bicim('kisa_tepki_pay', k_o)} → {bicim('kisa_tepki_pay', k_b)}")
    out.append({"ad": "review_buyuyor", "tetik": t,
                "metin": (", ".join(parca) or "review payı büyüyor") + " (delegasyon yerine kontrol döngüsü)"})
    # 3) odak uzun ama çıktı yok: mevcut tüm çıktı sinyalleri önceki ortalamanın yarısının altında
    sinyal = [(k, b[k], o[k]) for k in ("commit", "commit_probot", "not_tik") if b[k] is not None and o[k]]
    if od_b is None or od_o is None or not sinyal:
        t = None
    else:
        t = od_b >= od_o * 0.9 and all(x < y * CIKTI_DUSUK for _, x, y in sinyal)
    out.append({"ad": "bos_odak", "tetik": t,
                "metin": f"PC odak {bicim('odak_dk_gun', od_b)} sürdü ama çıktı düştü ("
                         + ", ".join(f"{OLCULER[k][0].lower()} {bicim(k, y)} → {bicim(k, x)}" for k, x, y in sinyal)
                         + ")"})
    # 3b) review azaldı ama teslim de durdu (hiç bakmamak)
    cp_b, cp_o = b["commit_probot"], o["commit_probot"]
    t = None if None in (r_b, r_o, cp_b) or not cp_o else (r_b <= r_o - REVIEW_FARK and cp_b < cp_o * CIKTI_DUSUK)
    out.append({"ad": "review_teslim", "tetik": t,
                "metin": f"review payı {bicim('review_pay', r_o)} → {bicim('review_pay', r_b)} düştü ama Probot "
                         f"commit {bicim('commit_probot', cp_o)} → {bicim('commit_probot', cp_b)} (bakmamak, "
                         f"delegasyon değil)"})
    return out


def saglik_kontrolu(b: dict, o: dict) -> dict:
    """Uyku kısalırken odak/ders artıyor → 'ödünç'. Yalnız md dosyasına yazılır."""
    u = b["uyku_ort_sa"]
    art = _artti(b["odak_dk_gun"], o["odak_dk_gun"], ODAK_ARTIS) or _artti(b["ogrenme_ders_sa"], o["ogrenme_ders_sa"],
                                                                          ODAK_ARTIS)
    t = None if u is None else (u < UYKU_ALT and art)
    return {"ad": "uyku_odunc", "tetik": t,
            "metin": f"uyku {bicim('uyku_ort_sa', u)} (< {_sayi(UYKU_ALT)}) iken odak/ders arttı: ödünç, sürdürülemez"}


def hukum(hafta: str, bugun: dt.date, V: dict, hedefler: list[dict]) -> dict:
    gunler = hafta_gunleri(hafta)
    onceki = [gunler[0] - dt.timedelta(days=k) for k in range(28, 0, -1)]
    b, o = olc(V, gunler, bugun), olc(V, onceki, bugun)
    taz = tazelik(V, gunler, bugun)
    hd = [hedef_durumu(h, b.get(h["olcu"])) for h in hedefler]
    for x in hd:
        x["onceki"] = o.get(x["olcu"])
    hile = hile_kontrolleri(b, o)
    sag = saglik_kontrolu(b, o)
    satirlar = uc_satir(hafta, b, o, taz, hd, hile)
    return {"hafta": hafta, "bugun": bugun.isoformat(), "bu": b, "onceki": o, "tazelik": taz, "hedefler": hd,
            "hile": hile, "saglik": sag, "satirlar": satirlar, "ogrenme_ozet": V.get("ogrenme_ozet")}


def uc_satir(hafta: str, b: dict, o: dict, taz: dict, hd: list[dict], hile: list[dict]) -> list[str]:
    """3 satır. Yalnız sağlık DIŞI ölçülerden kurulur (bp metnine gider)."""
    z = taz["zihin"]
    nz = b["_n"]["zihin"]
    on = ""
    if z["durum"] == "yok":
        on = f"VERİ YOK: zihin verisi bu haftayı kapsamıyor (son gün {z['son'] or '—'}, bayat). "
    elif z["durum"] == "bayat":
        eksik = (dt.date.fromisoformat(z["beklenen"]) - dt.date.fromisoformat(z["son"])).days
        on = f"VERİ BAYAT: zihin son gün {z['son']}, beklenen {z['beklenen']} ({eksik} gün eksik). "
    if nz and nz < 7:
        on += f"[{nz}/7 gün] "
    hd_s = [x for x in hd if not x["saglik"]]
    # 1) zaman nereye gitti
    if b["toplam_sa"] is None:
        s1 = on + "Agent dikkati ölçülemedi."
    else:
        kova = [(KOVA_AD[k], b[f"{k}_pay"]) for k in ("uretim", "operasyon", "review", "burokrasi", "meta")]
        kova.append(("ders+öğrenme", b["ogrenme_ders_pay"]))
        kova = ", ".join(f"{a} {bicim('review_pay', p)}" + (f" ({bicim('ogrenme_ders_sa', b['ogrenme_ders_sa'])})"
                                                            if a == "ders+öğrenme" else "")
                         for a, p in sorted(kova, key=lambda x: -(x[1] or 0)))
        s1 = (f"{on}Agent dikkati {bicim('toplam_sa', b['toplam_sa'])} (önceki 4 hf {bicim('toplam_sa', o['toplam_sa'])})"
              f": {kova}.")
        if b["hizali_dk_gun"] is not None:
            s1 += (f" Hedefe hizalı odak {bicim('hizali_dk_gun', b['hizali_dk_gun'])} (önceki "
                   f"{bicim('hizali_dk_gun', o['hizali_dk_gun'])}).")
    say = hedef_sayimi(hd_s)
    if say:
        s1 += " Hedef: " + ", ".join(f"{n} {ad}" for ad, n in say) + "."
    # 2) çelişki
    tetik = [h for h in hile if h["tetik"]]
    if tetik:
        s2 = "; ".join(h["metin"] for h in tetik) + "."
    else:
        bak = [h for h in hile if h["tetik"] is not None]
        geride = sorted((x for x in hd_s if x["durum"] in ("geride", "sınır aşıldı")),
                        key=lambda x: (x["durum"] != "sınır aşıldı", x["ilerleme"] if x["ilerleme"] is not None else 0))
        s2 = f"Metrik oyunu işareti yok ({len(bak)}/{len(hile)} kontrol ölçülebildi)."
        if geride:
            x = geride[0]
            s2 += (f" En büyük açık: {x['ad'].lower()} {bicim(x['olcu'], x['deger'])} (taban "
                   f"{bicim(x['olcu'], x['taban'])}, hedef {bicim(x['olcu'], x['hedef'])}).")
    # 3) tek öneri
    if z["durum"] == "yok":
        s3 = VERI_ONERI
    elif tetik:
        s3 = HILE_ONERI[tetik[0]["ad"]]
    else:
        aday = sorted((x for x in hd_s if x["durum"] in ("geride", "sınır aşıldı", "ilerliyor") and x["olcu"] in ONERI),
                      key=lambda x: ({"sınır aşıldı": 0, "geride": 1, "ilerliyor": 2}[x["durum"]],
                                     x["ilerleme"] if x["ilerleme"] is not None else 0))
        s3 = ONERI[aday[0]["olcu"]] if aday else "Aynı düzeni koru; bir hedefi bir basamak yükselt."
        if z["durum"] == "bayat":
            s3 += " (Önce zihin hattını tazele.)"
    return [s1, s2, s3]


# ------------------------------------------------------------------------------------------- çıktı
def bp_metni(H: dict) -> str:
    s = H["satirlar"]
    return f"[hakem] {H['hafta']}\n1) {s[0]}\n2) {s[1]}\n3) {s[2]}"


def md(H: dict) -> str:
    b, o = H["bu"], H["onceki"]
    s = H["satirlar"]
    L = [f"# Hakem {H['hafta']}", "", f"Üretildi: {H['bugun']} · karşılaştırma: önceki 4 ISO hafta (28 gün)", "",
         f"1. **Zaman nereye gitti?** {s[0]}", f"2. **Hangi metrik hangi hedefle çelişiyor?** {s[1]}",
         f"3. **Gelecek hafta tek öneri:** {s[2]}", "", "## Hedefler", "",
         "| Hedef | Bu hafta | Önceki 4 hf | Taban | Hedef | Durum |", "|---|--:|--:|--:|--:|---|"]
    for x in (x for x in H["hedefler"] if not x["saglik"]):
        k = x["olcu"]
        hed = ("≤ " if x["yon"] == "sinir" else "") + bicim(k, x["hedef"])
        L.append(f"| {x['ad']} | {bicim(k, x['deger'])} | {bicim(k, x['onceki'])} | {bicim(k, x['taban'])} | {hed} "
                 f"| {x['durum']} |")
    L += ["", ogrenme_notu(H), "", "## Sinyaller", "", "| Ölçü | Bu hafta | Önceki 4 hf |", "|---|--:|--:|"]
    for k in ("toplam_sa", "ogrenme_ders_sa", "ogrenme_eski_sa", "uretim_pay", "operasyon_pay", "meta_pay", "odak_dk_gun",
              "hizali_dk_gun", "commit", "commit_probot", "commit_adet", "not_tik"):
        L.append(f"| {OLCULER[k][0]} | {bicim(k, b[k])} | {bicim(k, o[k])} |")
    L += ["", "## Reward hacking kontrolleri", "", "| Kontrol | Sonuç |", "|---|---|"]
    for h in H["hile"]:
        L.append(f"| {h['ad']} | {'TETİK: ' + h['metin'] if h['tetik'] else ('ölçülemedi' if h['tetik'] is None else 'yok')} |")
    L += ["", "## Veri", "", "| Kaynak | Durum | Son gün | Beklenen | Bu hafta gün |", "|---|---|---|---|--:|"]
    for ad, t in H["tazelik"].items():
        L.append(f"| {ad} | {t['durum']} | {t['son'] or '—'} | {t['beklenen']} | {b['_n'].get(ad, '—')} |")
    # sağlık: yalnız bu dosyada; bp metnine ve sayfalara girmez
    L += ["", "## Sağlık (yalnız bu dosyada)", "", "| Hedef | Bu hafta | Önceki 4 hf | Taban | Hedef | Durum |",
          "|---|--:|--:|--:|--:|---|"]
    for x in (x for x in H["hedefler"] if x["saglik"]):
        k = x["olcu"]
        L.append(f"| {x['ad']} | {bicim(k, x['deger'])} | {bicim(k, x['onceki'])} | {bicim(k, x['taban'])} "
                 f"| {bicim(k, x['hedef'])} | {x['durum']} |")
    L += ["", "| Beslenme | Bu hafta | Önceki 4 hf |", "|---|--:|--:|"]
    for k in BESLENME_OLCU:
        L.append(f"| {OLCULER[k][0]} | {bicim(k, b.get(k))} | {bicim(k, o.get(k))} |")
    L.append(f"| Kayıtlı gün (bu hafta / önceki) | {b['_n'].get('beslenme', 0)} | {o['_n'].get('beslenme', 0)} |")
    sg = H["saglik"]
    L.append("")
    L.append(f"Ödünç kontrolü: {'TETİK: ' + sg['metin'] if sg['tetik'] else ('ölçülemedi' if sg['tetik'] is None else 'yok')}")
    return "\n".join(L) + "\n"


def ogrenme_notu(H: dict) -> str:
    """Öğrenme ölçüsünün ne olduğu + sınıflayıcı doğruluğu + bu haftanın düzeltilmiş tahmini (agent adı yok)."""
    if H["bu"].get("_ogrenme_olcu") != "tarz":
        return ("Öğrenme ölçüsü: ESKİ (zihin ÖĞRENME kovası; cfv.ogrenme çıktısı yok ya da bayat). Öğreten agent "
                "konuşmaları tarzına göre sayılmadı.")
    oz = H.get("ogrenme_ozet") or {}
    d = oz.get("dogrulama") or {}
    w = (oz.get("haftalar") or {}).get(H["hafta"]) or {}
    s = ("Öğrenme ölçüsü: konuşma tarzı (soru sorma, açıklama isteme, kendini sınatma = öğrenme; iş verme, review, "
         "düzeltme = yönetme), 30 dk parça, öğreten agent öncülü; laptop öğreten agentları odak süresi × pay.")
    if d.get("tur_n"):
        s += (f" Ayrık hafta {d.get('hafta')}: tur doğruluğu %{_sayi(100 * d['tur_dogruluk'], 0)} (n={d['tur_n']}),"
              f" parça doğruluğu %{_sayi(100 * (d.get('dogruluk') or 0), 0)} (n={d.get('n')}).")
    if w.get("ci90_alt_sa") is not None:
        s += (f" Bu hafta hataya göre düzeltilmiş tahmin {bicim('ogrenme_sa', w.get('ogrenme_duzeltilmis_sa'))},"
              f" %90 aralık {_sayi(w['ci90_alt_sa'])}–{_sayi(w['ci90_ust_sa'])} sa/hf.")
    return s


def hedefleri_oku(p: Path) -> list[dict]:
    d = json.loads(p.read_text(encoding="utf-8"))
    hed = d["hedefler"] if isinstance(d, dict) else d
    for h in hed:
        eksik = {"ad", "olcu", "taban", "hedef", "yon"} - set(h)
        if eksik:
            raise ValueError(f"hedef eksik alan: {sorted(eksik)}")
        if h["olcu"] not in OLCULER:
            raise ValueError(f"bilinmeyen ölçü: {h['olcu']}")
        if h["yon"] not in ("artir", "azalt", "sinir"):
            raise ValueError(f"bilinmeyen yön: {h['yon']}")
    return hed


def yaz(p: Path, text: str) -> None:
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def gonder(txt: str) -> str | None:
    try:
        p = subprocess.run(["bp", "msg", "cfv-main", txt], capture_output=True, text=True, timeout=60)
        return None if p.returncode == 0 else f"bp rc={p.returncode}"
    except (OSError, subprocess.SubprocessError) as e:
        return f"bp: {type(e).__name__}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hafta", help="YYYY-Www (varsayılan: Pazar ise bu hafta, değilse biten son hafta)")
    ap.add_argument("--dry-run", action="store_true", help="dosya yazma, bp msg gönderme; md'yi ekrana bas")
    ap.add_argument("--bugun", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    bugun = dt.date.fromisoformat(a.bugun) if a.bugun else dt.datetime.now(DEFAULT_TZ).date()
    hafta = a.hafta or varsayilan_hafta(bugun)
    try:
        hafta_gunleri(hafta)
    except ValueError as e:
        ap.error(str(e))
    hp = db.data_dir() / "config" / "hedefler.json"
    try:
        hedefler = hedefleri_oku(hp)
    except (OSError, ValueError, KeyError) as e:
        print(f"hakem: hedefler okunamadı ({hp}): {e}", file=sys.stderr)
        return 2
    if hp.stat().st_mode & 0o077:
        print(f"hakem: uyarı: {hp} izni 600 değil", file=sys.stderr)
    H = hukum(hafta, bugun, yukle(hafta, bugun), hedefler)
    metin, bp = md(H), bp_metni(H)
    if a.dry_run:
        sys.stdout.write(metin + "\n--- bp metni (GÖNDERİLMEDİ) ---\n" + bp + "\n")
        return 0
    out = db.data_dir() / "processed" / "hakem" / f"{hafta}.md"
    yaz(out, metin)
    hata = gonder(bp)
    print(json.dumps({"hafta": hafta, "dosya": str(out), "zihin": H["tazelik"]["zihin"]["durum"],
                      "tetik": [h["ad"] for h in H["hile"] if h["tetik"]], "bp_hata": hata}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
