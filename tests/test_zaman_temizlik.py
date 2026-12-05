"""/zaman temizliği (cfv-main 5 Ara, /srv/cfv/arayuz/zaman/RAPOR.md §0): Tuna'nın kendisi ve adı çözülmemiş WhatsApp
takma adları kişi düğümü olmaz; "[wt]" takvim kopyaları hiçbir uçta görünmez ve sayılmaz. Yalnız sentetik veri."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import json  # noqa: E402
import sqlite3

import pytest

from cfv_site import data, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

GUN = "2025-03-10"


@pytest.mark.parametrize("ad", ["+EAA=", "+Ab3x/Qz9==", "+90 555 000 11 22", "905550001122", "123456789012@lid",
                                "905550001122@s.whatsapp.net", "", None, "  "])
def test_cozulmemis_ad(ad):
    assert data.cozulmemis_ad(ad)


@pytest.mark.parametrize("ad", ["Deniz Kaya", "Ali", "Ayşe 2", "Mert (okul)", "ali@ornek.com"])
def test_cozulmus_ad(ad):
    assert not data.cozulmemis_ad(ad)


def test_kopya_basligi():
    assert data.kopya_basligi("[wt] Kod yazma") and data.kopya_basligi("  [WT] x")
    assert not data.kopya_basligi("Toplantı [wt]") and not data.kopya_basligi(None)


@pytest.fixture
def db(tmp_path, monkeypatch):
    p = tmp_path / "cfv.sqlite"
    synth.generate(p, scale=0.2, seed=3)
    c = sqlite3.connect(p)
    sid = c.execute("SELECT id FROM source LIMIT 1").fetchone()[0]
    once = dict(c.execute("SELECT kind, count(*) FROM event WHERE local_date = ? GROUP BY 1", (GUN,)).fetchall())

    def kisi(ad, alias):
        pid = c.execute("INSERT INTO person (display_name) VALUES (?)", (ad,)).lastrowid
        c.execute("INSERT INTO person_alias (person_id, source_kind, alias, name) VALUES (?, 'whatsapp', ?, ?)", (pid, alias, ad))
        return pid

    def olay(kind, title, ext, kim=None):
        eid = c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, local_date, title, payload) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (sid, ext, kind, f"{GUN}T10:00:00Z", GUN, title,
                         json.dumps({"chat_jid": "dm@s.whatsapp.net", "chat_type": "dm"}) if kind == "whatsapp" else None
                         )).lastrowid
        if kim:
            c.execute("INSERT INTO event_person (event_id, person_id, role) VALUES (?, ?, 'counterpart')", (eid, kim))
        return eid

    # çok mesajlı iki kişi: biri çözülmemiş takma ad, biri Tuna'nın kendisi (sentetik ad) → ikisi de en ağır olur
    lid = kisi("+EAA=", "999000111222@lid")
    ben = kisi("Örnek Sahip", "905550009999@s.whatsapp.net")
    for i in range(400):
        olay("whatsapp", "dm", f"lid-{i}", lid)
        olay("whatsapp", "dm", f"ben-{i}", ben)
    wt = olay("calendar", "[wt] Kod yazma", "wt-1")
    c.commit()
    c.close()
    (tmp_path / "kendi.json").write_text(json.dumps({"adlar": ["Örnek Sahip"]}))
    monkeypatch.setenv("CFV_SITE_KENDI", str(tmp_path / "kendi.json"))
    return Store(p, Decisions(tmp_path / "dec.sqlite"), require_synthetic=True), lid, ben, wt, once


def test_kisi_dugumu_temiz(db):
    s, lid, ben, wt, once = db
    m = s.model()
    W = s.window("2025-03-01", "2025-03-31")
    P = [n for n in W["nodes"] if n["type"] == "person"]
    ids = {n["id"] for n in P}
    assert P and f"p:{m.canon_of_person[lid]}" not in ids and f"p:{m.canon_of_person[ben]}" not in ids
    assert not any(data.cozulmemis_ad(n["label"]) for n in P)
    assert m.canon_of_person[ben] in m.kendi
    # mesajlar yoğunlukta kalır (yalnız düğüm olmaz)
    D = s.density(GUN, GUN)["buckets"][0]
    assert D["whatsapp"] == once.get("whatsapp", 0) + 800


def test_wt_kopyasi_yok(db):
    s, lid, ben, wt, once = db
    W = s.window("2025-03-01", "2025-03-31")
    assert f"c:{wt}" not in {n["id"] for n in W["nodes"]}
    assert not any(data.kopya_basligi(n["label"]) for n in W["nodes"] if n["type"] == "calendar")
    assert s.calendar_event(wt) is None
    assert s.density(GUN, GUN)["buckets"][0].get("calendar", 0) == once.get("calendar", 0)


def test_kendi_dosyasi_yoksa_yalniz_ben(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_KENDI", str(tmp_path / "yok.json"))
    assert data.kendi_adlari() == frozenset({"ben"})
