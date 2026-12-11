"""Kalıcı kişi kimliği: takma adları kaynaklar arası eşleştir, her insana tek kalıcı uid ver.

Ingest her kaynaktaki her takma ad (source_kind, alias) için ayrı bir `person` açar ve person.id kalıcı değildir.
Bu modül her ingest sonunda (cfv ingest … → run) şunu yapar:

  1. öneri üretir → cfv.sqlite `person_match` (baştan yazılır):
       ingest              aynı person'a bağlı takma adlar (ör. rehber kaydı + numarasının JID'i)        1.0
       wa_lid_phone        WhatsApp '…@lid' ↔ '…@s.whatsapp.net' aynı numara (LID.sqlite / köprü)          0.99
       wa_contact_lid      WhatsApp LID ↔ rehber kaydı (ContactsV2 ZIDENTIFIER = rehber guid)            0.99
       photo_contact_uuid  Fotoğraflar kişisi ↔ rehber kaydı (carddav-uuids = ExternalUUID)              0.99
       contacts_phone      rehber numarası ↔ WhatsApp/telefon                                          0.97
       photo_contact_phone / photo_contact_email / email_addr / phone                               0.95
       kendi               Tuna'nın kendi adları (kendi.json)                                          0.99
       name_*              ad benzerliği (+ ortak grup / aynı gün birlikteliği)                         < 0.9
  2. Tuna'nın kararlarını (data/config/kimlik.sqlite `decision`; sitenin decisions.sqlite'ından göçer) ve eşiği
     geçen önerileri union-find ile birleştirir ('different' kararı o çifti hiçbir yoldan birleştirmez);
  3. her gruba kalıcı uid verir → kimlik.sqlite `persons` / `links` (+ değişiklik günlüğü `link_log`),
     cfv.sqlite `person_uid` (kopya). Grup büyürse uid korunur; iki uid birleşirse eskisi kalır, diğeri
     persons.merged_into ile ona yönlenir; grup bölünürse en büyük parça uid'i tutar.
  4. sağlık sayaçları → data/processed/kimlik-saglik.json (veri haritası okur).

Kişisel veri yalnız data/ altında; kodda ad yok (kendi adları kendi.json'dan).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import secrets
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from cfv import db

Key = tuple[str, str]

AUTO_MIN = 0.9  # bu güven ve üstü: onaysız birleşir (Tuna reddedebilir)

# Grup adı seçilirken hangi kaynağın adı önce gelir
NAME_RANK = {"contacts": 0, "iphone-photos": 1, "instagram": 2, "email": 3, "whatsapp": 4, "phone": 5}

METHOD_LABEL = {
    "ingest": "aynı kayıt",
    "wa_lid_phone": "WhatsApp numarası",
    "wa_contact_lid": "WhatsApp rehber kaydı",
    "photo_contact_uuid": "Fotoğraflar kişi kartı",
    "photo_contact_phone": "Fotoğraflar kart numarası",
    "photo_contact_email": "Fotoğraflar kart e-postası",
    "contacts_phone": "rehber telefonu",
    "phone": "aynı numara",
    "email_addr": "aynı e-posta",
    "kendi": "Tuna'nın kendisi",
    "name_exact": "aynı isim",
    "name_fuzzy": "benzer isim",
    "name_prefix": "isim kısaltması",
    "first_name": "aynı ilk isim",
    "email_name": "e-posta adı",
}


# ---------------------------------------------------------------- adlar

def norm_name(s: str | None) -> str:
    """Karşılaştırma için ad: Türkçe katlama, aksansız, küçük harf, yalnız harf ve boşluk."""
    if not s:
        return ""
    s = s.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z\s.]", " ", s)
    return " ".join(s.split())


def phone_digits(alias: str) -> str | None:
    """WhatsApp JID ('900001234567@s.whatsapp.net') ya da rehber numarası → yalnız rakam. LID/grup → None."""
    head = alias.split("@", 1)[0]
    if alias.endswith(("@g.us", "@lid")) or "-" in head:
        return None
    d = re.sub(r"\D", "", head)
    return d if len(d) >= 8 else None


def email_local_name(alias: str) -> str:
    """'asli.kaya@ornek.com' → 'asli kaya'."""
    local = alias.split("@", 1)[0]
    return norm_name(re.sub(r"[._\-+0-9]+", " ", local))


# ---------------------------------------------------------------- veri yapıları

@dataclass
class Alias:
    key: Key
    person_id: int
    name: str
    norm: str


@dataclass
class Candidate:
    a: Key
    b: Key
    method: str
    confidence: float
    evidence: dict = field(default_factory=dict)


def _pair(a: Key, b: Key) -> tuple[Key, Key]:
    return (a, b) if a <= b else (b, a)


BOZUK_AD = re.compile(r"^\+[A-Za-z0-9+/]*={1,2}$")   # WhatsApp LID üyesinin ad yerine gelen base64'ü ("+EAA=")


def load_aliases(conn) -> dict[Key, Alias]:
    out = {}
    for pid, sk, alias, name, disp in conn.execute(
            "SELECT pa.person_id, pa.source_kind, pa.alias, pa.name, p.display_name "
            "FROM person_alias pa JOIN person p ON p.id = pa.person_id WHERE p.is_me = 0"):
        nm = next((x for x in (name, disp) if x and not BOZUK_AD.match(x)), alias)
        out[(sk, alias)] = Alias((sk, alias), pid, nm, norm_name(nm))
    return out


class Cands:
    """Çift başına en güçlü öneri (aynı çift farklı yöntemlerle gelirse güçlüsü kalır, diğerleri kanıta yazılır)."""

    def __init__(self):
        self.best: dict[tuple[Key, Key], Candidate] = {}

    def put(self, a: Key, b: Key, method: str, conf: float, **ev):
        if a == b:
            return
        a, b = _pair(a, b)
        cur = self.best.get((a, b))
        if cur is None:
            self.best[(a, b)] = Candidate(a, b, method, round(conf, 3), ev)
        elif conf > cur.confidence:
            also = cur.evidence.get("also", []) + [cur.method]
            self.best[(a, b)] = Candidate(a, b, method, round(conf, 3), {**ev, "also": also})
        elif method != cur.method and method not in cur.evidence.get("also", []):
            cur.evidence.setdefault("also", []).append(method)

    def values(self) -> list[Candidate]:
        return list(self.best.values())


# ---------------------------------------------------------------- kimlik bilgisi (attr) eşleşmeleri

def alias_attrs(conn, aliases: dict[Key, Alias]) -> dict[tuple[str, str], set[Key]]:
    """(attr, value) → bu bilgiyi taşıyan takma adlar: person_attr + takma adın kendisinden çıkanlar."""
    idx: dict[tuple[str, str], set[Key]] = defaultdict(set)
    for k in aliases:
        sk, al = k
        if sk == "whatsapp" and al.endswith("@s.whatsapp.net"):
            d = phone_digits(al)
            if d:
                idx[("phone", "+" + d)].add(k)
        elif sk == "phone" and al.startswith("+"):
            idx[("phone", al)].add(k)
        elif sk == "email":
            idx[("email", al.lower())].add(k)
        elif sk == "contacts":
            idx[("abguid", al)].add(k)
            if al.startswith("+"):   # eski/sentetik rehber takma adı: numaranın kendisi
                idx[("phone", al)].add(k)
    has = conn is not None and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='person_attr'").fetchone()
    if has:
        for sk, al, attr, val in conn.execute("SELECT source_kind, alias, attr, value FROM person_attr"):
            if (sk, al) in aliases:
                idx[(attr, val)].add((sk, al))
    return idx


def attr_method(attr: str, a: Key, b: Key) -> tuple[str, float] | None:
    kinds = {a[0], b[0]}
    if attr == "abguid":
        return ("wa_contact_lid", 0.99) if kinds == {"whatsapp", "contacts"} else None
    if attr == "carddav":
        if kinds == {"iphone-photos", "contacts"}:
            return "photo_contact_uuid", 0.99
        return ("photo_contact_uuid", 0.95) if kinds == {"iphone-photos"} else None
    if attr == "phone":
        if kinds == {"whatsapp"}:
            lid = a[1].endswith("@lid") + b[1].endswith("@lid")
            return ("wa_lid_phone", 0.99) if lid == 1 else ("wa_lid_phone", 0.9) if lid == 2 else None
        if "iphone-photos" in kinds:
            return ("photo_contact_phone", 0.95) if "contacts" in kinds else ("phone", 0.93)
        if "contacts" in kinds:
            return "contacts_phone", 0.97
        return "phone", 0.95
    if attr == "email":
        if kinds == {"iphone-photos", "contacts"}:
            return "photo_contact_email", 0.95
        return ("email_addr", 0.95) if len(kinds) == 2 else None
    return None


MAX_SHARED = 8  # bir numarayı/e-postayı bundan çok takma ad paylaşıyorsa (ortak hat, kurum adresi) öneri yok


def attr_candidates(conn, aliases: dict[Key, Alias], out: Cands, stats: Counter):
    for (attr, val), keys in alias_attrs(conn, aliases).items():
        if len(keys) < 2:
            continue
        persons = {aliases[k].person_id for k in keys}
        if len(keys) > MAX_SHARED or sum(1 for k in keys if k[0] == "contacts") > 1 and len(persons) > 1:
            stats[f"attr_shared_{attr}"] += 1   # birden çok rehber kaydı aynı bilgiyi taşıyor: belirsiz
            continue
        ks = sorted(keys)
        for i, a in enumerate(ks):
            for b in ks[i + 1:]:
                m = attr_method(attr, a, b)
                if m:
                    out.put(a, b, m[0], m[1], attr=attr)


def ingest_candidates(aliases: dict[Key, Alias], out: Cands):
    """Ingest'in aynı person'a bağladığı takma adlar (rehber kaydı + numarası gibi) aynı insandır."""
    by_pid: dict[int, list[Key]] = defaultdict(list)
    for k, al in aliases.items():
        by_pid[al.person_id].append(k)
    for keys in by_pid.values():
        keys.sort()
        for b in keys[1:]:
            out.put(keys[0], b, "ingest", 1.0)


def kendi_candidates(aliases: dict[Key, Alias], kendi: frozenset[str], out: Cands) -> set[Key]:
    mine = sorted(k for k, al in aliases.items() if al.norm and al.norm in kendi)
    for b in mine[1:]:
        out.put(mine[0], b, "kendi", 0.99)
    return set(mine)


# ---------------------------------------------------------------- ad eşleşmeleri

_TAG = re.compile(r"^[A-ZÇĞİÖŞÜ]{1,3}$")


def name_tags(name: str | None) -> frozenset[str]:
    """strip_tags'in attığı etiketler ('Aslı Kaya NF' → {'NF'})."""
    toks = (name or "").split()
    kept = strip_tags(name).split()
    return frozenset(toks[len(kept):])


def strip_tags(name: str | None) -> str:
    """Tuna'nın rehber etiket soneklerini at: 'Aslı Kaya NF' → 'Aslı Kaya', 'Can L R' → 'Can'.
    Yalnız sondaki en çok iki 1–3 büyük harfli token; tamamı büyük harf yazılmış adlara ('ALİ VELİ') dokunulmaz,
    nokta ile yazılmış baş harf ('K.') kalır."""
    toks = (name or "").split()
    if not any(t != t.upper() for t in toks):
        return " ".join(toks)
    n = 0
    while n < 2 and len(toks) - n > 1 and _TAG.match(toks[-1 - n]):
        n += 1
    return " ".join(toks[:len(toks) - n])


def clean_norm(name: str | None) -> str:
    return norm_name(strip_tags(name)).replace(".", "").strip()


def jaro_winkler(a: str, b: str, p: float = 0.1) -> float:
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    win = max(la, lb) // 2 - 1
    ma, mb = [False] * la, [False] * lb
    m = 0
    for i, c in enumerate(a):
        for j in range(max(0, i - win), min(lb, i + win + 1)):
            if not mb[j] and b[j] == c:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t, j = 0, 0
    for i in range(la):
        if ma[i]:
            while not mb[j]:
                j += 1
            t += a[i] != b[j]
            j += 1
    jaro = (m / la + m / lb + (m - t / 2) / m) / 3
    pre = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        pre += 1
    return jaro + pre * p * (1 - jaro)


def token_set(ta: list[str], tb: list[str], tok_min: float = 0.9) -> float:
    """Kısa adın her token'ı uzun adda (JW ≥ tok_min) var mı: eşleşen oran × ortalama benzerlik."""
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if not short:
        return 0.0
    tot, used = 0.0, set()
    for t in short:
        best, bj = 0.0, None
        for j, u in enumerate(long_):
            if j not in used:
                s = jaro_winkler(t, u)
                if s > best:
                    best, bj = s, j
        if best < tok_min:
            return 0.0
        used.add(bj)
        tot += best
    return tot / len(short)


@dataclass
class Evidence:
    """Grup (ön birleştirme) düzeyinde birlikte görünme: olay sayısı, günler, WhatsApp grupları, yakın kişiler."""
    events: dict = field(default_factory=dict)     # kök → olay sayısı
    days: dict = field(default_factory=dict)       # kök → {gün}
    wa_groups: dict = field(default_factory=dict)  # kök → {grup jid}
    near: dict = field(default_factory=dict)       # kök → {başka kök}

    def ozet(self, ra: Key, rb: Key) -> dict:
        o = {"ortak_grup": len(self.wa_groups.get(ra, set()) & self.wa_groups.get(rb, set())),
             "ayni_gun": len(self.days.get(ra, set()) & self.days.get(rb, set())),
             "ortak_kisi": len((self.near.get(ra, set()) & self.near.get(rb, set())) - {ra, rb})}
        return {k: v for k, v in o.items() if v > 0}


NEAR_MAX = 10   # bir olayda bundan çok kişi varsa (kalabalık foto / toplu e-posta) yakınlık sayılmaz


def evidence(conn, aliases: dict[Key, Alias], root_of: dict[Key, Key], skip_pids: set[int] = frozenset()) -> Evidence:
    ev = Evidence()
    root_of_pid: dict[int, Key] = {}
    for k, al in aliases.items():
        root_of_pid.setdefault(al.person_id, root_of[k])
    if conn is None:
        return ev
    has = conn.execute("SELECT 1 FROM sqlite_master WHERE name='event_person'").fetchone()
    if not has:
        return ev
    events: Counter = Counter()
    days: dict[Key, set] = defaultdict(set)
    groups: dict[Key, set] = defaultdict(set)
    by_event: dict[int, set] = defaultdict(set)
    for eid, pid, day, kind, ctype, chat in conn.execute(
            "SELECT ep.event_id, ep.person_id, e.local_date, e.kind, "
            "CASE WHEN e.kind='whatsapp' THEN json_extract(e.payload, '$.chat_type') END, "
            "CASE WHEN e.kind='whatsapp' THEN json_extract(e.payload, '$.chat_jid') END "
            "FROM event_person ep JOIN event e ON e.id = ep.event_id "
            "WHERE ep.role != 'agent_counterpart' AND e.kind != 'dream'"):
        r = root_of_pid.get(pid)
        if r is None or pid in skip_pids:
            continue
        events[r] += 1
        if day:
            days[r].add(day)
        if ctype == "group" and chat:
            groups[r].add(chat)
        elif kind in ("photo", "video", "email", "calendar"):
            by_event[eid].add(r)
    near: dict[Key, set] = defaultdict(set)
    for rs in by_event.values():
        if 1 < len(rs) <= NEAR_MAX:
            for r in rs:
                near[r] |= rs - {r}
    ev.events, ev.days, ev.wa_groups, ev.near = dict(events), dict(days), dict(groups), dict(near)
    return ev


def name_score(na: str, nb: str) -> tuple[str, float] | None:
    """İki temiz ad → (yöntem, taban güven) ya da None."""
    ta, tb = na.split(), nb.split()
    if not ta or not tb:
        return None
    if len(ta) > 1 and len(tb) > 1:
        if na == nb:
            return "name_exact", 0.8
        ts = token_set(ta, tb)
        if ts and len(ta) == len(tb):      # aynı sayıda token, hepsi çok benzer (yazım farkı / sıra)
            return ("name_exact", 0.78) if ts == 1.0 else ("name_fuzzy", round(0.6 + 0.15 * (ts - 0.9) / 0.1, 3))
        if ts:                             # kısa ad uzunun alt kümesi ('Ali Hoca' ⊂ 'Ali Hoca Okul'): zayıf
            return "name_fuzzy", round(0.55 + 0.1 * (ts - 0.9) / 0.1, 3)
        if jaro_winkler(ta[0], tb[0]) >= 0.92 and (
                ta[1].startswith(tb[1]) or tb[1].startswith(ta[1])):
            return "name_prefix", 0.6
        if jaro_winkler(na, nb) >= 0.95:
            return "name_fuzzy", 0.6
        return None
    if jaro_winkler(ta[0], tb[0]) >= 0.97:
        return "first_name", 0.25
    return None


# ad + birlikte görünme: otomatik birleşme ancak tam ad aynıysa ve kanıt güçlüyse; diğerleri onay bekler
NAME_AUTO_CAP = 0.92
NAME_CAP = 0.89


FIRST_NAME_MIN = 0.35  # yalnız ilk isim: tekil değilse ve kanıt yoksa öneri yazılmaz (kuyruğu boğar)


def boost(method: str, base: float, oz: dict, unique: bool, tag_clash: bool = False) -> float:
    b = -0.2 if tag_clash else 0.0
    g, d, k = oz.get("ortak_grup", 0), oz.get("ayni_gun", 0), oz.get("ortak_kisi", 0)
    b += 0.05 if g >= 1 else 0
    b += 0.05 if g >= 3 else 0
    b += 0.05 if d >= 3 else 0
    b += 0.05 if d >= 10 else 0
    b += 0.05 if k >= 2 else 0
    if method == "first_name":
        return round(min(0.6, base + (0.2 if unique else 0) + b), 3)
    cap = NAME_AUTO_CAP if (method == "name_exact" and unique and d >= 10 and (g >= 1 or k >= 2)) else NAME_CAP
    return round(min(cap, base + b), 3)


def name_candidates(aliases: dict[Key, Alias], out: Cands, skip: set[Key] = frozenset(),
                    root_of: dict[Key, Key] | None = None, ev: Evidence | None = None):
    """Farklı kaynaklardaki takma adlar arasında ad önerileri (etiket sonekleri atılmış, Jaro-Winkler + token
    kümesi), ortak WhatsApp grubu / aynı gün / ortak yakın kişi güveni artırır. Aynı kaynak içinde öneri yok
    (WhatsApp'ta iki 'Deniz' iki ayrı numaradır); ön birleştirmede zaten aynı grupta olanlar atlanır."""
    root_of = root_of or {k: k for k in aliases}
    ev = ev or Evidence()
    clean: dict[Key, str] = {}
    buckets: dict[str, list[tuple[Alias, str, bool]]] = defaultdict(list)
    for al in aliases.values():
        if al.key in skip or al.key[0] == "phone":
            continue
        n = clean_norm(al.name)
        clean[al.key] = n
        names = [(n, False)]
        if al.key[0] == "email":
            names.append((email_local_name(al.key[1]).replace(".", ""), True))
        for nm, via in names:
            if nm:
                buckets[nm.split()[0][:3]].append((al, nm, via))
    # bir kaynakta bu temiz adla kaç kayıt var (tekil ad daha anlamlı)
    per_kind: Counter = Counter((k[0], n) for k, n in clean.items() if n)
    first_kind: Counter = Counter((k[0], n.split()[0]) for k, n in clean.items() if n)
    for items in buckets.values():
        if len(items) > 400:  # çok yaygın ilk hece: yalnız çok kelimeli adlar
            items = [it for it in items if len(it[1].split()) > 1]
        for i, (a, na, va) in enumerate(items):
            for b, nb, vb in items[i + 1:]:
                if a.key[0] == b.key[0] or root_of[a.key] == root_of[b.key]:
                    continue
                sc = name_score(na, nb)
                if not sc:
                    continue
                method, base = sc
                if (va or vb) and method != "first_name":
                    method, base = "email_name", min(base, 0.7)
                if method == "first_name":
                    unique = (first_kind[(a.key[0], na.split()[0])] == 1 and
                              first_kind[(b.key[0], nb.split()[0])] == 1)
                else:
                    unique = per_kind[(a.key[0], clean[a.key])] == 1 and per_kind[(b.key[0], clean[b.key])] == 1
                oz = ev.ozet(root_of[a.key], root_of[b.key])
                tga, tgb = name_tags(a.name), name_tags(b.name)
                clash = bool(tga and tgb and not tga & tgb)   # ikisi de etiketli, ortak etiket yok
                conf = boost(method, base, oz, unique, clash)
                if method == "first_name" and conf < FIRST_NAME_MIN or conf <= 0.2:
                    continue
                extra = {"farkli_etiket": True} if clash else {}
                out.put(a.key, b.key, method, conf, names=[a.name, b.name], unique=unique, **oz, **extra)


def strong_candidates(aliases: dict[Key, Alias], conn=None, kendi: frozenset[str] = frozenset(),
                      stats: Counter | None = None) -> tuple[Cands, set[Key]]:
    stats = stats if stats is not None else Counter()
    out = Cands()
    ingest_candidates(aliases, out)
    mine = kendi_candidates(aliases, kendi, out)
    attr_candidates(conn, aliases, out, stats)
    return out, mine


def compute_all(aliases: dict[Key, Alias], conn=None, kendi: frozenset[str] = frozenset(),
                stats: Counter | None = None, effective: dict | None = None
                ) -> tuple[list[Candidate], dict[Key, Key], Evidence]:
    """Güçlü öneriler (ingest / kimlik bilgisi / kendi) → ön birleştirme → kanıt → ad önerileri.
    → (öneriler, ön grup kökü, kanıt)."""
    out, mine = strong_candidates(aliases, conn, kendi, stats)
    root_of = build(aliases, out.values(), effective or {})["group_of"]
    ev = evidence(conn, aliases, root_of, {aliases[k].person_id for k in mine})
    name_candidates(aliases, out, skip=mine, root_of=root_of, ev=ev)
    return out.values(), root_of, ev


def compute_candidates(aliases: dict[Key, Alias], conn=None, kendi: frozenset[str] = frozenset(),
                       stats: Counter | None = None) -> list[Candidate]:
    return compute_all(aliases, conn, kendi, stats)[0]


def read_candidates(conn, aliases: dict[Key, Alias]) -> list[Candidate]:
    """cfv.sqlite'ta person_match doluysa onu kullan (ingest üretir), yoksa burada hesapla."""
    has = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='person_match'").fetchone()
    if not has or not conn.execute("SELECT 1 FROM person_match LIMIT 1").fetchone():
        return compute_candidates(aliases, conn)
    out = []
    for r in conn.execute("SELECT a_kind, a_alias, b_kind, b_alias, method, confidence, evidence "
                          "FROM person_match"):
        a, b = _pair((r[0], r[1]), (r[2], r[3]))
        if a in aliases and b in aliases:
            out.append(Candidate(a, b, r[4], r[5], json.loads(r[6]) if r[6] else {}))
    return out


# ---------------------------------------------------------------- birleştirme

@dataclass
class Edge:
    a: Key
    b: Key
    via: str               # 'auto' | 'tuna'
    method: str            # öneri yöntemi ya da 'manual'
    confidence: float
    decision_id: int | None = None


class Groups:
    """Union-find; 'different' kısıtlarını grup düzeyinde korur."""

    def __init__(self, keys):
        self.parent = {k: k for k in keys}
        self.members = {k: {k} for k in keys}
        self.blocked: dict[Key, set[Key]] = defaultdict(set)  # takma ad → asla birleşmeyeceği adlar

    def find(self, k: Key) -> Key:
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def block(self, a: Key, b: Key):
        self.blocked[a].add(b)
        self.blocked[b].add(a)

    def conflict(self, ra: Key, rb: Key) -> bool:
        small, big = sorted((self.members[ra], self.members[rb]), key=len)
        return any(self.blocked[m] & big for m in small)

    def union(self, a: Key, b: Key) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if self.conflict(ra, rb):
            return False
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra] |= self.members.pop(rb)
        return True


def build(aliases: dict[Key, Alias], candidates: list[Candidate], effective: dict) -> dict:
    """→ {'group_of': Key→kök, 'groups': kök→[Key], 'edges': kök→[Edge], 'status': çift→durum}.

    durum: 'auto' (otomatik birleşti), 'same'/'different' (Tuna), 'pending', 'blocked'
    (otomatik ama 'different' kısıtı engelledi), 'implied' (başka bağlarla zaten aynı grupta)."""
    g = Groups(aliases.keys())
    status: dict[tuple[Key, Key], str] = {}
    edges: list[Edge] = []
    for (a, b), d in effective.items():
        if d["verdict"] == "different" and a in aliases and b in aliases:
            g.block(a, b)
    # önce Tuna'nın 'same' kararları (eski → yeni), sonra otomatikler (güvenli → az güvenli)
    for (a, b), d in sorted(effective.items(), key=lambda kv: kv[1]["id"]):
        if d["verdict"] == "same" and a in aliases and b in aliases:
            if g.union(a, b):
                edges.append(Edge(a, b, "tuna", "manual", 1.0, d["id"]))
    cands = sorted(candidates, key=lambda c: (-c.confidence, c.a, c.b))
    for c in cands:
        d = effective.get((c.a, c.b))
        if d:
            status[(c.a, c.b)] = d["verdict"]
            if d["verdict"] == "same":
                for e in edges:
                    if (e.a, e.b) == (c.a, c.b):
                        e.method, e.confidence = c.method, c.confidence
            continue
        if c.confidence >= AUTO_MIN:
            if g.find(c.a) == g.find(c.b):
                status[(c.a, c.b)] = "implied"
            elif g.union(c.a, c.b):
                status[(c.a, c.b)] = "auto"
                edges.append(Edge(c.a, c.b, "auto", c.method, c.confidence))
            else:
                status[(c.a, c.b)] = "blocked"
    for c in cands:
        if (c.a, c.b) not in status:
            status[(c.a, c.b)] = "implied" if g.find(c.a) == g.find(c.b) else "pending"
    group_of = {k: g.find(k) for k in aliases}
    groups: dict[Key, list[Key]] = defaultdict(list)
    for k, r in group_of.items():
        groups[r].append(k)
    gedges: dict[Key, list[Edge]] = defaultdict(list)
    for e in edges:
        gedges[group_of[e.a]].append(e)
    return {"group_of": group_of, "groups": dict(groups), "edges": dict(gedges), "status": status}


def group_name(keys: list[Key], aliases: dict[Key, Alias]) -> str:
    def rank(k):
        al = aliases[k]
        return (al.name == k[1], NAME_RANK.get(k[0], 9), -len(al.norm.split()), al.name)   # takma adın kendisi en son
    return aliases[min(keys, key=rank)].name


# ---------------------------------------------------------------- dosyalar

_REAL_ROOT = Path("/mnt/depo1/cfv/data")


def _real_data() -> bool:
    try:
        return db.data_dir().resolve() == _REAL_ROOT.resolve()
    except OSError:
        return False


def kimlik_path() -> Path:
    if os.environ.get("CFV_KIMLIK"):
        return Path(os.environ["CFV_KIMLIK"])
    # kendi klasöründe (700): site servisine yalnız bu klasör için yazma izni verilir (config/'in geri kalanı değil)
    return db.data_dir() / "config" / "kimlik" / "kimlik.sqlite"


def site_decisions_path() -> Path | None:
    """Sitenin karar dosyası (göç kaynağı). Gerçek veri kökündeyken sitenin servis yolu da denenir."""
    if os.environ.get("CFV_SITE_DECISIONS"):
        return Path(os.environ["CFV_SITE_DECISIONS"])
    for p in [db.data_dir() / "config" / "decisions.sqlite"] + (
            [Path("/var/lib/cfv-site/decisions.sqlite")] if _real_data() else []):
        if p.exists():
            return p
    return None


def kendi_adlari() -> frozenset[str]:
    """Tuna'nın kendi adları (norm). Repo herkese açık: ad koda yazılmaz (kendi.json, {"adlar": [...]})."""
    p = os.environ.get("CFV_SITE_KENDI") or ("/var/lib/cfv-site/kendi.json" if _real_data() else None)
    adlar = set()
    if p:
        try:
            d = json.loads(Path(p).read_text(encoding="utf-8"))
            adlar |= {norm_name(x) for x in d.get("adlar", []) if isinstance(x, str)}
        except (OSError, ValueError, AttributeError):
            pass
    # tek kelimelik ad (yalnız ilk isim) başkalarını da yakalar: yalnız tam adlar
    return frozenset(a for a in adlar if len(a.split()) > 1)


KIMLIK_SCHEMA = """
CREATE TABLE IF NOT EXISTS persons (
    uid         TEXT PRIMARY KEY,
    ad          TEXT NOT NULL,
    is_me       INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    merged_into TEXT                    -- başka uid ile birleşti: hedef (satır silinmez)
);
CREATE TABLE IF NOT EXISTS links (
    uid         TEXT NOT NULL REFERENCES persons(uid),
    source_kind TEXT NOT NULL,
    external_id TEXT NOT NULL,
    confidence  REAL NOT NULL,
    method      TEXT NOT NULL,          -- bu takma adı gruba bağlayan öneri yöntemi ('tek' = yalnız)
    karar       TEXT NOT NULL,          -- 'tek' | 'ingest' | 'auto' | 'tuna'
    at          TEXT NOT NULL,          -- bu uid'e ilk bağlandığı an (UTC)
    PRIMARY KEY (source_kind, external_id)
);
CREATE INDEX IF NOT EXISTS links_uid ON links (uid);
CREATE TABLE IF NOT EXISTS link_log (   -- yalnız eklenir: takma adın uid'i değişti
    at TEXT NOT NULL, source_kind TEXT NOT NULL, external_id TEXT NOT NULL,
    old_uid TEXT, new_uid TEXT NOT NULL, method TEXT, karar TEXT
);
CREATE TABLE IF NOT EXISTS decision (   -- Tuna'nın kararları; satır silinmez (geri alma = undone_at)
    id        INTEGER PRIMARY KEY,
    at        TEXT NOT NULL,
    a_kind TEXT NOT NULL, a_alias TEXT NOT NULL,
    b_kind TEXT NOT NULL, b_alias TEXT NOT NULL,
    verdict   TEXT NOT NULL CHECK (verdict IN ('same', 'different')),
    undone_at TEXT,
    note      TEXT,
    origin    TEXT,                     -- 'site' = decisions.sqlite'tan göçtü
    origin_id INTEGER,
    UNIQUE (origin, origin_id)
);
CREATE INDEX IF NOT EXISTS decision_pair ON decision (a_kind, a_alias, b_kind, b_alias);
-- İnceleme kuyruğu adayları (site okur; sözleşme /srv/cfv/arayuz/KIMLIK-KUYRUK.md). tur='alias' satırlarını
-- cfv.kimlik her koşuda günceller (id'ler korunur); 'yuz' / 'instagram' satırları kendi üreticilerinindir.
CREATE TABLE IF NOT EXISTS aday (
    id     INTEGER PRIMARY KEY,
    tur    TEXT NOT NULL,               -- 'alias' | 'yuz' | 'instagram'
    a_kind TEXT NOT NULL, a_alias TEXT NOT NULL,
    b_kind TEXT NOT NULL, b_alias TEXT NOT NULL,
    etki   INTEGER NOT NULL DEFAULT 0,  -- iki tarafın toplam olay sayısı
    guven  REAL NOT NULL,
    yontem TEXT,
    ozet   TEXT,                        -- JSON (alias: ortak_grup / ayni_gun / ortak_kisi)
    at     TEXT,
    UNIQUE (tur, a_kind, a_alias, b_kind, b_alias)
);
-- site sözleşmesindeki adlar
CREATE VIEW IF NOT EXISTS kisi AS SELECT uid, ad, is_me FROM persons WHERE merged_into IS NULL;
CREATE VIEW IF NOT EXISTS uye AS SELECT uid, source_kind AS kind, external_id AS alias FROM links;
"""


def open_kimlik(path: Path | None = None) -> sqlite3.Connection:
    path = path or kimlik_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name == "kimlik":
        path.parent.chmod(0o700)
    new = not path.exists()
    old = os.umask(0o077)
    try:
        k = sqlite3.connect(path)
    finally:
        os.umask(old)
    if new or path.stat().st_mode & 0o077:
        os.chmod(path, 0o600)
    # WAL değil: site dosyayı salt-okunur bağlanmış diskte (ProtectSystem=strict) mode=ro ile açar
    k.execute("PRAGMA journal_mode = DELETE")
    k.execute("PRAGMA busy_timeout = 10000")
    k.executescript(KIMLIK_SCHEMA)
    return k


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sync_decisions(k: sqlite3.Connection, site_path: Path | None) -> int:
    """Sitenin decisions.sqlite'ındaki kararları aynı takma ad anahtarıyla kimlik.sqlite'a göçür
    (yeni satır eklenir, geri alma işareti güncellenir; hiçbir satır silinmez)."""
    if site_path is None or not site_path.exists():
        return 0
    s = sqlite3.connect(f"file:{site_path}?mode=ro", uri=True)
    n = 0
    try:
        rows = s.execute("SELECT id, at, a_kind, a_alias, b_kind, b_alias, verdict, undone_at, note "
                         "FROM decision ORDER BY id").fetchall()
    except sqlite3.Error:
        return 0
    finally:
        s.close()
    with k:
        for r in rows:
            (a_k, a_a), (b_k, b_a) = _pair((r[2], r[3]), (r[4], r[5]))
            n += k.execute(
                "INSERT OR IGNORE INTO decision (at, a_kind, a_alias, b_kind, b_alias, verdict, undone_at, note, "
                "origin, origin_id) VALUES (?,?,?,?,?,?,?,?, 'site', ?)",
                (r[1], a_k, a_a, b_k, b_a, r[6], r[7], r[8], r[0])).rowcount
            if r[7]:
                k.execute("UPDATE decision SET undone_at=? WHERE origin='site' AND origin_id=? AND undone_at IS NULL",
                          (r[7], r[0]))
    return n


def karar_yaz(a: Key, b: Key, verdict: str, kaynak: str = "site", note: str | None = None,
              path: Path | None = None) -> int:
    """Tuna'nın kararı (site çağırır). Satır silinmez; aynı çiftin önceki geçerli kararı geri alınmış sayılır."""
    if verdict not in ("same", "different"):
        raise ValueError(verdict)
    (ak, aa), (bk, ba) = _pair(tuple(a), tuple(b))
    k = open_kimlik(path)
    try:
        with k:
            now = _now()
            k.execute("UPDATE decision SET undone_at=? WHERE a_kind=? AND a_alias=? AND b_kind=? AND b_alias=? "
                      "AND undone_at IS NULL", (now, ak, aa, bk, ba))
            return k.execute("INSERT INTO decision (at, a_kind, a_alias, b_kind, b_alias, verdict, note, origin) "
                             "VALUES (?,?,?,?,?,?,?,?)", (now, ak, aa, bk, ba, verdict, note, kaynak)).lastrowid
    finally:
        k.close()


def geri_al(decision_id: int, path: Path | None = None) -> bool:
    k = open_kimlik(path)
    try:
        with k:
            return k.execute("UPDATE decision SET undone_at=? WHERE id=? AND undone_at IS NULL",
                             (_now(), decision_id)).rowcount == 1
    finally:
        k.close()


def effective_decisions(k: sqlite3.Connection) -> dict:
    """Çift → geri alınmamış en son karar ({'id', 'verdict', 'at'})."""
    out = {}
    for i, at, ak, aa, bk, ba, v in k.execute(
            "SELECT id, at, a_kind, a_alias, b_kind, b_alias, verdict FROM decision "
            "WHERE undone_at IS NULL ORDER BY at, id"):
        out[_pair((ak, aa), (bk, ba))] = {"id": i, "verdict": v, "at": at}
    return out


# ---------------------------------------------------------------- uid

def new_uid(taken) -> str:
    while True:
        u = "k" + secrets.token_hex(5)
        if u not in taken:
            return u


def _reach(keys: list[Key], edges: list[Edge], root: Key) -> dict[Key, tuple[str, float, str]]:
    """Grup içinde kökten BFS: her takma ad → (yöntem, güven, karar) onu gruba bağlayan kenardan."""
    adj: dict[Key, list[tuple[Key, Edge]]] = defaultdict(list)
    for e in edges:
        adj[e.a].append((e.b, e))
        adj[e.b].append((e.a, e))
    def lab(e: Edge) -> tuple[str, float, str]:
        karar = "tuna" if e.via == "tuna" else ("ingest" if e.method == "ingest" else "auto")
        return e.method, e.confidence, karar

    out = {root: ("tek", 1.0, "tek")}
    if adj[root]:   # kök: kendi en güçlü bağıyla etiketlenir
        out[root] = lab(max((e for _, e in adj[root]), key=lambda e: e.confidence))
    q = [root]
    while q:
        cur = q.pop(0)
        for nb, e in sorted(adj[cur], key=lambda x: (-x[1].confidence, x[0])):
            if nb not in out:
                out[nb] = lab(e)
                q.append(nb)
    for k in keys:
        out.setdefault(k, ("tek", 1.0, "tek"))
    return out


def assign_uids(k: sqlite3.Connection, aliases: dict[Key, Alias], r: dict, is_me: set[Key]) -> dict:
    """Grupları kalıcı uid'lere eşle, kimlik.sqlite'ı güncelle. → {'uid_of': Key→uid, 'stats': {...}}."""
    now = _now()
    links = {(sk, ext): (uid, at) for uid, sk, ext, at in k.execute(
        "SELECT uid, source_kind, external_id, at FROM links")}
    persons = {u: (c, m) for u, c, m in k.execute("SELECT uid, created_at, merged_into FROM persons")}
    claimed: set[str] = set()
    uid_of_root: dict[Key, str] = {}
    st = Counter()
    groups = sorted(r["groups"].items(), key=lambda kv: (-len(kv[1]), min(kv[1])))
    for root, keys in groups:
        votes = Counter(links[x][0] for x in keys if x in links)
        pick = None
        for u, _ in sorted(votes.items(), key=lambda uv: (-uv[1], persons.get(uv[0], ("~",))[0], uv[0])):
            if u not in claimed:
                pick = u
                break
        if pick is None:
            pick = new_uid(persons.keys() | claimed)
            st["yeni_uid"] += 1
        claimed.add(pick)
        uid_of_root[root] = pick
    merged = {}
    for root, keys in r["groups"].items():
        for x in keys:
            old = links.get(x, (None,))[0]
            if old and old not in claimed and old != uid_of_root[root]:
                merged[old] = uid_of_root[root]
    uid_of = {x: uid_of_root[root] for x, root in r["group_of"].items()}
    karar_of: dict[Key, str] = {}
    with k:
        for root, keys in r["groups"].items():
            u = uid_of_root[root]
            name = group_name(keys, aliases)
            me = int(any(x in is_me for x in keys))
            if u in persons:
                k.execute("UPDATE persons SET ad=?, is_me=?, updated_at=?, merged_into=NULL WHERE uid=?",
                          (name, me, now, u))
            else:
                k.execute("INSERT INTO persons VALUES (?,?,?,?,?,NULL)", (u, name, me, now, now))
            reach = _reach(keys, r["edges"].get(root, []), root)
            for x in keys:
                method, conf, karar = reach[x]
                karar_of[x] = karar
                old = links.get(x)
                if old is None or old[0] != u:
                    k.execute("INSERT INTO link_log VALUES (?,?,?,?,?,?,?)",
                              (now, x[0], x[1], old[0] if old else None, u, method, karar))
                    st["yeni_bag" if old is None else "tasinan_bag"] += 1
                at = old[1] if old and old[0] == u else now
                k.execute("INSERT OR REPLACE INTO links VALUES (?,?,?,?,?,?,?)",
                          (u, x[0], x[1], conf, method, karar, at))
        for old, tgt in merged.items():
            k.execute("UPDATE persons SET merged_into=?, updated_at=? WHERE uid=?", (tgt, now, old))
        st["birlesen_uid"] = len(merged)
    return {"uid_of": uid_of, "karar_of": karar_of, "stats": dict(st)}


# ---------------------------------------------------------------- yüz kümeleri (cfv-photos)

YUZ_KIND = "yuz"
YUZ_AUTO_YONTEM = {"apple-ad"}   # Apple'ın kendi kişi etiketi: kümeyi otomatik bağlayabilir (≤0.95)
YUZ_CAP = 0.85                   # diğer yöntemler (takvim/whatsapp/rehber) Tuna onayı bekler
YUZ_RANK = ("iphone-photos", "contacts", "whatsapp", "instagram", "email", "phone")


def yuz_dir() -> Path:
    return Path(os.environ["CFV_YUZ"]) if os.environ.get("CFV_YUZ") else db.data_dir() / "processed" / "yuz"


def yuz_esleme(path: Path | None = None) -> dict[str, str]:
    """cfv-photos yeniden kümelemede değişen küme kimlikleri: yuz/esleme.jsonl {"eski","yeni"} (yalnız eklenir), zincir çözülür."""
    f = (path or yuz_dir()) / "esleme.jsonl"
    m: dict[str, str] = {}
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("eski"), str) and isinstance(r.get("yeni"), str):
                m[r["eski"]] = r["yeni"]
    for a in list(m):
        seen, b = {a}, m[a]
        while b in m and b not in seen:
            seen.add(b)
            b = m[b]
        m[a] = b
    return m


def remap_yuz(effective: dict, esleme: dict[str, str]) -> dict:
    """Eski küme kimliğine verilmiş kararları yeni kimliğe taşır (aynı çiftte daha yeni karar varsa o kalır)."""
    if not esleme:
        return effective
    out: dict = {}
    for pair, d in sorted(effective.items(), key=lambda kv: (kv[1]["at"] or "", kv[1]["id"])):
        a, b = pair
        a = (a[0], esleme.get(a[1], a[1])) if a[0] == YUZ_KIND else a
        b = (b[0], esleme.get(b[1], b[1])) if b[0] == YUZ_KIND else b
        out[_pair(a, b)] = d
    return out


def _live_uid(u: str, merged: dict[str, str]) -> str:
    seen = set()
    while u in merged and merged[u] and u not in seen:
        seen.add(u)
        u = merged[u]
    return u


def load_yuz(k: sqlite3.Connection, aliases: dict[Key, Alias], path: Path | None = None,
             stats: Counter | None = None) -> tuple[dict[Key, Alias], list[Candidate], dict[str, dict]]:
    """cfv-photos kumeler.jsonl → (('yuz', küme) sözde takma adları, aday önerileri, küme → kart özeti).
    Aday: uid (kimlik.sqlite) ya da apple_person_uuid ('iphone-photos' takma adı) üzerinden bir takma ada bağlanır.
    Aynı (takma ad, küme, yöntem) birden çok kez gelirse (ör. aynı uid'e iki whatsapp-dm adayı) güçlüsü kalır,
    diğerlerinin kanıtı 'also_kanit'e eklenir; atılan sayısı stats['yuz_cift_aday'] (person_match PK'si tekil ister)."""
    f = (path or yuz_dir()) / "kumeler.jsonl"
    if not f.exists():
        return {}, [], {}
    merged = dict(k.execute("SELECT uid, merged_into FROM persons WHERE merged_into IS NOT NULL").fetchall())
    members: dict[str, list[Key]] = defaultdict(list)
    for u, sk, ext in k.execute("SELECT uid, source_kind, external_id FROM links"):
        if (sk, ext) in aliases:
            members[u].append((sk, ext))
    rank = {kd: i for i, kd in enumerate(YUZ_RANK)}
    eski_kirpik: dict[str, list] = {}
    for b, oz in k.execute("SELECT b_alias, ozet FROM aday WHERE tur = 'yuz' AND ozet IS NOT NULL"):
        try:
            kp = json.loads(oz).get("kirpik")
        except (ValueError, AttributeError):
            continue
        if isinstance(kp, list) and kp:
            eski_kirpik[b] = kp
    by_pid: dict[int, list[Key]] = defaultdict(list)
    for x, al in aliases.items():
        by_pid[al.person_id].append(x)
    yal: dict[Key, Alias] = {}
    cands: dict[tuple[Key, Key, str], Candidate] = {}
    meta: dict[str, dict] = {}
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kume = rec.get("kume")
        if not isinstance(kume, str) or not kume:
            continue
        key = (YUZ_KIND, kume)
        adaylar = [a for a in rec.get("adaylar") or [] if isinstance(a, dict)]
        ad = next((a.get("ad") for a in adaylar if a.get("ad")), None)
        yal[key] = Alias(key, -(i + 1), ad or kume, norm_name(ad) if ad else "")
        meta[kume] = {"kume": kume, "yuz_sayisi": int(rec.get("yuz_sayisi") or 0),
                      "ilk_ay": (rec.get("ilk") or "")[:7] or None, "son_ay": (rec.get("son") or "")[:7] or None,
                      "aday_ad": ad, "kirpik": [x for x in (rec.get("kirpik") or []) if isinstance(x, str)][:6]
                      or eski_kirpik.get(kume, [])}   # kirp.py henüz yazmadıysa önceki kırpıkları koru
        for a in adaylar:
            tgt = None
            if a.get("uid"):
                ms = members.get(_live_uid(a["uid"], merged), [])
                tgt = min(ms, key=lambda m: (rank.get(m[0], 9), m)) if ms else None
            if tgt is None and a.get("apple_person_uuid"):
                t = ("iphone-photos", a["apple_person_uuid"])
                tgt = t if t in aliases else None
            if tgt is None and isinstance(a.get("wa_jid"), str) and a["wa_jid"]:
                j = a["wa_jid"]
                t = ("whatsapp", j if "@" in j else j + "@s.whatsapp.net")
                tgt = t if t in aliases else None
            if tgt is None and a.get("cfv_person_id") is not None:   # aynı ingest'in person.id'si (kalıcı değil)
                ms = by_pid.get(a["cfv_person_id"], [])
                tgt = min(ms, key=lambda m: (rank.get(m[0], 9), m)) if ms else None
            if tgt is None:
                continue
            yon = re.sub(r"[^a-z0-9]+", "_", str(a.get("yontem") or "").lower()).strip("_") or "bilinmiyor"
            try:
                g = max(0.0, min(1.0, float(a.get("guven") or 0)))
            except (TypeError, ValueError):
                g = 0.0
            g = min(g, 0.95) if yon.replace("_", "-") in YUZ_AUTO_YONTEM else min(g, YUZ_CAP)
            ev = {"kanit": str(a["kanit"])[:200]} if a.get("kanit") else {}
            a_, b_ = _pair(tgt, key)
            c = Candidate(a_, b_, f"yuz_{yon}", round(g, 3), ev)
            cur = cands.get((a_, b_, c.method))
            if cur is None:
                cands[(a_, b_, c.method)] = c
                continue
            if stats is not None:
                stats["yuz_cift_aday"] += 1
            keep, drop = (c, cur) if c.confidence > cur.confidence else (cur, c)
            also = cur.evidence.get("also_kanit", []) + c.evidence.get("also_kanit", [])
            if drop.evidence.get("kanit"):
                also.append(drop.evidence["kanit"])
            keep.evidence = {k_: v for k_, v in keep.evidence.items() if k_ != "also_kanit"}
            if also:
                keep.evidence["also_kanit"] = also[:5]
            cands[(a_, b_, c.method)] = keep
    return yal, list(cands.values()), meta


# ---------------------------------------------------------------- sağlık

def health(aliases: dict[Key, Alias], r: dict, conn) -> dict:
    """Veri haritası sayaçları: çift kayıt, çözülmemiş LID, bekleyen öneri."""
    groups = {root: [x for x in g if x[0] != YUZ_KIND] for root, g in r["groups"].items()}
    groups = {root: g for root, g in groups.items() if g}
    aliases = {x: a for x, a in aliases.items() if x[0] != YUZ_KIND}
    multi_pid = [g for g in groups.values() if len({aliases[x].person_id for x in g}) > 1]
    lid_keys = [x for x in aliases if x[0] == "whatsapp" and x[1].endswith("@lid")]
    lid_phone = {a for (a,) in conn.execute(
        "SELECT alias FROM person_attr WHERE source_kind='whatsapp' AND attr='phone' AND alias LIKE '%@lid'")} \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='person_attr'").fetchone() else set()
    unresolved = [x for x in lid_keys if x[1] not in lid_phone and len(groups[r["group_of"][x]]) == 1]
    yuz = [x for x in r["group_of"] if x[0] == YUZ_KIND]
    st = Counter(r["status"].values())
    return {
        "at": _now(),
        "takma_ad": len(aliases),
        "kisi_uid": len(groups),
        "cfv_person": len({a.person_id for a in aliases.values()}),
        # çift kayıt: aynı insan için cfv'de birden çok person satırı (uid birleştirir, ingest ayrı tutar)
        "cift_kayit_grup": len(multi_pid),
        "cift_kayit_fazla_person": sum(len({aliases[x].person_id for x in g}) - 1 for g in multi_pid),
        "lid": len(lid_keys),
        "lid_telefonlu": sum(1 for x in lid_keys if x[1] in lid_phone),
        "lid_cozulmemis": len(unresolved),
        "oneri_bekleyen": st.get("pending", 0),
        "oneri_otomatik": st.get("auto", 0),
        "oneri_engellenen": st.get("blocked", 0),
        "karar_ayni": st.get("same", 0),
        "karar_farkli": st.get("different", 0),
        "yuz_kume": len(yuz),
        "yuz_bagli": sum(1 for x in yuz if len(r["groups"][r["group_of"][x]]) > 1),
    }


# ---------------------------------------------------------------- tek koşu

def yuz_etki(yuz: int, olay: int) -> int:
    """Yüz kartı sırası: yüz sayısı baskın, kişinin olayları log ağırlık (log(2+olay): olaysız kişide de > 0)."""
    return round(yuz * math.log(2 + olay))


def write_aday(k: sqlite3.Connection, cands: list[Candidate], status: dict, root_of: dict[Key, Key],
               ev: Evidence, yuz_meta: dict[str, dict] | None = None,
               names: dict[Key, str] | None = None, bagli_yuz: set[Key] | None = None) -> int:
    """Bekleyen öneriler → kimlik.sqlite aday (tur='alias' | 'yuz', b = ('yuz', küme)); id'ler korunur, artık
    beklemeyenler silinir (aday türetilmiş bir liste; kararlar decision'da kalır)."""
    now = _now()
    yuz_meta = yuz_meta or {}
    rows = []
    for c in cands:
        if status.get((c.a, c.b)) != "pending":
            continue
        ra, rb = root_of.get(c.a, c.a), root_of.get(c.b, c.b)
        if c.b[0] == YUZ_KIND:
            if bagli_yuz and c.b in bagli_yuz:   # küme zaten bir kişiye bağlı (Apple etiketi/karar): diğer adaylar sorulmaz
                continue
            m = yuz_meta.get(c.b[1], {})
            oz = {x: v for x, v in m.items() if v not in (None, [], "")}
            rows.append(("yuz", c.a[0], c.a[1], c.b[0], c.b[1], yuz_etki(m.get("yuz_sayisi", 0), ev.events.get(ra, 0)),
                         c.confidence, c.method, json.dumps(oz, ensure_ascii=False), now))
            continue
        etki = ev.events.get(ra, 0) + ev.events.get(rb, 0)
        if "instagram" in (c.a[0], c.b[0]) and c.a[0] != c.b[0]:
            # sözleşme: b = Instagram hesabı; ozet kart alanları (kullanıcı, görünen ad, DM sayısı, ilk/son ay)
            (o, ro), (ig, ri) = ((c.a, ra), (c.b, rb)) if c.b[0] == "instagram" else ((c.b, rb), (c.a, ra))
            days = sorted(ev.days.get(ri, ()))
            oz = {"kullanici": None if ig[1].startswith(("t:", "ad:")) else ig[1],
                  "gorunen_ad": names.get(ig) if names else None, "dm": ev.events.get(ri, 0),
                  "ilk_ay": days[0][:7] if days else None, "son_ay": days[-1][:7] if days else None,
                  **ev.ozet(ro, ri)}
            oz = {x: v for x, v in oz.items() if v not in (None, 0, "")}
            rows.append(("instagram", o[0], o[1], ig[0], ig[1], etki, c.confidence, c.method,
                         json.dumps(oz, ensure_ascii=False), now))
            continue
        oz = ev.ozet(ra, rb)
        rows.append(("alias", c.a[0], c.a[1], c.b[0], c.b[1], etki,
                     c.confidence, c.method, json.dumps(oz) if oz else None, now))
    with k:
        k.execute("CREATE TEMP TABLE IF NOT EXISTS _yeni (tur, a_kind, a_alias, b_kind, b_alias)")
        k.execute("DELETE FROM _yeni")
        k.executemany("INSERT INTO _yeni VALUES (?,?,?,?,?)", [r[0:5] for r in rows])
        k.execute("DELETE FROM aday WHERE tur IN ('alias', 'yuz', 'instagram') AND (tur, a_kind, a_alias, b_kind, b_alias) NOT IN "
                  "(SELECT tur, a_kind, a_alias, b_kind, b_alias FROM _yeni)")
        k.executemany(
            "INSERT INTO aday (tur, a_kind, a_alias, b_kind, b_alias, etki, guven, yontem, ozet, at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (tur, a_kind, a_alias, b_kind, b_alias) DO UPDATE SET "
            "etki=excluded.etki, guven=excluded.guven, yontem=excluded.yontem, ozet=excluded.ozet", rows)
    return len(rows)


def calibration(cands: list[Candidate], effective: dict) -> dict:
    """Kararlı çiftlerde yöntem × güven kovası → aynı / farklı sayısı (eşik ayarı için)."""
    out: dict[str, Counter] = defaultdict(Counter)
    for c in cands:
        d = effective.get((c.a, c.b))
        if d:
            out[f"{c.method}@{int(c.confidence * 10) / 10:.1f}"][d["verdict"]] += 1
    return {k: dict(v) for k, v in sorted(out.items())}


def run(conn: sqlite3.Connection, kimlik: Path | None = None, *, write_health: bool = True) -> dict:
    """Öneri → person_match, karar göçü, birleştirme, uid → kimlik.sqlite + person_uid + aday, sağlık json."""
    conn.execute("PRAGMA busy_timeout = 120000")   # canlı DB'de başka yazıcı (site/hafif tur) varsa bekle
    conn.executescript(db.schema_sql())
    aliases = load_aliases(conn)
    kendi = kendi_adlari()
    stats: Counter = Counter()
    k = open_kimlik(kimlik)
    try:
        migrated = sync_decisions(k, site_decisions_path())
        effective = remap_yuz(effective_decisions(k), yuz_esleme())
        cands, root_of, ev = compute_all(aliases, conn, kendi, stats, effective)
        yal, ycands, ymeta = load_yuz(k, aliases, stats=stats)
        cands = list(cands) + ycands
        with conn:
            conn.execute("DELETE FROM person_match")
            conn.executemany(
                "INSERT INTO person_match VALUES (?,?,?,?,?,?,?)",
                [(c.a[0], c.a[1], c.b[0], c.b[1], c.method, c.confidence,
                  json.dumps(c.evidence, ensure_ascii=False) if c.evidence else None) for c in cands])
        allal = {**aliases, **yal}
        r = build(allal, cands, effective)
        is_me = {x for x, al in aliases.items() if al.norm in kendi}
        # bağlanmamış yüz kümesi kişi değildir: uid almaz (yalnız bir insana bağlanınca links'e girer)
        ru = dict(r, groups={root: g for root, g in r["groups"].items() if any(x[0] != YUZ_KIND for x in g)})
        ru["group_of"] = {x: root for x, root in r["group_of"].items() if root in ru["groups"]}
        res = assign_uids(k, allal, ru, is_me)
        n_aday = write_aday(k, cands, r["status"], root_of, ev, ymeta, {x: a.name for x, a in aliases.items()},
                            {x for x in ru["group_of"] if x[0] == YUZ_KIND})
    finally:
        k.close()
    with conn:
        conn.execute("DELETE FROM person_uid")
        conn.executemany("INSERT INTO person_uid VALUES (?,?,?,?)", [
            (x[0], x[1], u, res["karar_of"][x]) for x, u in res["uid_of"].items()])
    h = health(allal, r, conn)
    h["aday"] = n_aday
    h["kalibrasyon"] = calibration(cands, effective)
    if write_health:
        p = db.data_dir() / "processed" / "kimlik-saglik.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
    by_method = Counter(c.method for c in cands)
    return {**h, "oneri": len(cands), "karar_gocu": migrated, **res["stats"],
            "yontem": dict(by_method), **dict(stats)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="cfv kimlik", description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, default=None)
    a = ap.parse_args(argv)
    conn = db.connect(a.db)
    print(json.dumps(run(conn), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
