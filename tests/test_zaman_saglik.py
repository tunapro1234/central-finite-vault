"""/zaman sağlık süzgeci (cfv-main 5 Ara, /srv/cfv/arayuz/zaman/RAPOR.md temizlik): takvim/not başlığı ya da WhatsApp
grup adı sağlık sözcüğü taşıyan olay hiçbir zaman ucunda görünmez ve hiçbir sayıma girmez. Yalnız sentetik veri."""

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


@pytest.mark.parametrize("b", ["Uyku", "uyku saati", "Kilo ölçümü", "TARTI", "Kalori takibi", "Diyet planı",
                               "diet grubu", "Öğün 2", "Sinir krizi", "öfke günlüğü", "İLAÇ", "Doktor randevusu",
                               "Yatış 23:30", "Sleep", "uyudum", "DIET", "SINIR", "Takviye", "D vitamini",
                               "kreatin al", "Magnezyum", "protein tozu", "Beslenme", "uyan", "Uyandı"])
def test_saglik_basligi_yakalar(b):
    assert data.saglik_basligi(b)


@pytest.mark.parametrize("b", [None, "", "Konser", "Uyum toplantısı", "Sınır kapısı", "Kilometre taşı", "Proje",
                               "Toplantı", "Ders: MATH201"])
def test_saglik_basligi_dokunmaz(b):
    assert not data.saglik_basligi(b)


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "cfv.sqlite"
    synth.generate(p, scale=0.2, seed=3)
    c = sqlite3.connect(p)
    sid = c.execute("SELECT id FROM source LIMIT 1").fetchone()[0]
    pid = c.execute("SELECT person_id FROM event_person ep JOIN event e ON e.id = ep.event_id "
                    "WHERE e.kind = 'whatsapp' LIMIT 1").fetchone()[0]
    once = dict(c.execute("SELECT kind, count(*) FROM event WHERE local_date = ? GROUP BY 1", (GUN,)).fetchall())

    def ekle(kind, title, payload=None, kisi=None, ext=None, body="gövde"):
        cur = c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, local_date, title, body, payload) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (sid, ext or f"test-{kind}-{title}", kind, f"{GUN}T10:00:00Z", GUN, title, body,
                         json.dumps(payload) if payload else None))
        if kisi:
            c.execute("INSERT INTO event_person (event_id, person_id, role) VALUES (?, ?, ?)", (cur.lastrowid, kisi,
                      "sender" if kind == "whatsapp" else "attendee"))
        return cur.lastrowid

    ids = {"uyku": ekle("calendar", "Uyku", kisi=pid), "kilo": ekle("calendar", "Kilo ölçümü"),
           "konser": ekle("calendar", "Konser test"), "not": ekle("note", "Diyet planı"),
           "notgovde": ekle("note", "Hafta sonu", body="alışveriş listesi\nsonra kalori hesabı"),
           "takvimgovde": ekle("calendar", "Randevu", body="Yer: merkez. Uyku testi sonuçları"),
           "notduz": ekle("note", "Okuma listesi", body="iki roman, bir deneme")}
    for i in range(5):
        ekle("whatsapp", "Diet grubu", {"chat_jid": "diet-test@g.us", "chat_type": "group"}, kisi=pid, ext=f"wa-{i}")
    c.commit()
    c.close()
    return p, ids, pid, once, tmp_path


def test_zaman_uclarinda_saglik_yok(db):
    p, ids, pid, once, tmp = db
    s = Store(p, Decisions(tmp / "dec.sqlite"), require_synthetic=True)
    m = s.model()
    # yoğunluk: yalnız sağlık dışı takvim olayı sayılır; not ve WA grubu sayıya girmez
    D = s.density(GUN, GUN)["buckets"][0]
    assert D.get("calendar", 0) == once.get("calendar", 0) + 1                        # yalnız "Konser test"
    assert D.get("note", 0) == once.get("note", 0) + 1 and D.get("whatsapp", 0) == once.get("whatsapp", 0)
    # grup sohbeti hiç yok
    assert "diet-test@g.us" not in m.chat_name and "diet-test@g.us" not in m.chat_day
    W = s.window("2025-03-01", "2025-03-31")
    etiket = [x["label"] for x in W["nodes"]]
    assert "Konser test" in etiket and not any(data.saglik_basligi(x) for x in etiket)
    assert f"c:{ids['uyku']}" not in {x["id"] for x in W["nodes"]}
    # olay ayrıntısı ve kişi sayfası
    assert s.calendar_event(ids["uyku"]) is None and s.calendar_event(ids["not"]) is None
    assert s.calendar_event(ids["konser"])["title"] == "Konser test"
    # gövdede sağlık sözcüğü: başlık masum olsa da gizli (ayrıntı ucu dahil); masum gövde görünür
    assert s.calendar_event(ids["notgovde"]) is None and s.calendar_event(ids["takvimgovde"]) is None
    assert s.calendar_event(ids["notduz"])["title"] == "Okuma listesi"
    cid = m.canon_of_person[pid]
    P = s.person(cid)
    assert all(e["id"] not in (ids["uyku"], ids["kilo"]) for e in P["events"])
    assert not any(data.saglik_basligi(g["name"]) for g in P["groups"])
    assert sum(n for d, k, n in m.pday[cid] if d == GUN and k == "calendar") == 0      # kişi ağırlığına girmez


def test_gizli_kosul_yalniz_tamsayi():
    assert data.gizli_kosul(frozenset()) == "1"
    assert data.gizli_kosul(frozenset({3, 1})) == "e.id NOT IN (1,3)"
