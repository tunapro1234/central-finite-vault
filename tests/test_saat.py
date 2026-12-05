"""/zaman saat düzeyi (/api/saat): şerit × dakika blokları. Yalnız izinli alanlar, mesaj sayısı DB ile tutarlı, sağlık ve
[wt] başlıkları yok, adı çözülmemiş kişinin adı yok, dosya okuyucuları yalnız saat + kategori alır. Yalnız sentetik veri."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import datetime as dt  # noqa: E402
import json
import sqlite3

import pytest

from cfv_site import saat, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions

IZINLI = {"s", "a", "b", "n", "kim", "ad", "k"}
SERIT = {"mesaj", "foto", "takvim", "odak", "video", "yer"}


@pytest.fixture(scope="module")
def ortam(tmp_path_factory):
    t = tmp_path_factory.mktemp("saat")
    p = t / "cfv.sqlite"
    synth.generate(p, scale=0.2, seed=3)
    c = sqlite3.connect(p)
    gun = c.execute("SELECT local_date FROM event WHERE kind = 'whatsapp' GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0]
    sid = c.execute("SELECT id FROM source LIMIT 1").fetchone()[0]
    for ext, title, saat_ in (("s1", "doktor randevusu", "09"), ("s2", "[wt] Kod yazma", "10"), ("s3", "Matematik dersi", "11")):
        c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, end_utc, local_date, title, payload) "
                  "VALUES (?, ?, 'calendar', ?, ?, ?, ?, '{}')",
                  (sid, ext, f"{gun}T{saat_}:00:00Z", f"{gun}T{saat_}:45:00Z", gun, title))
    pid = c.execute("INSERT INTO person (display_name) VALUES ('+EAA=')").lastrowid
    c.execute("INSERT INTO person_alias (person_id, source_kind, alias, name) VALUES (?, 'whatsapp', 'x@lid', '+EAA=')", (pid,))
    for i in range(30):
        eid = c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, local_date, title, body, payload) "
                        "VALUES (?, ?, 'whatsapp', ?, ?, 'dm', 'GIZLI METIN', ?)",
                        (sid, f"lid-{i}", f"{gun}T13:{i:02d}:00Z", gun,
                         json.dumps({"chat_jid": "lid@s.whatsapp.net", "chat_type": "dm"}))).lastrowid
        c.execute("INSERT INTO event_person (event_id, person_id, role) VALUES (?, ?, 'counterpart')", (eid, pid))
    c.commit()
    c.close()
    return Store(p, Decisions(t / "dec.sqlite"), require_synthetic=True), gun


def test_alanlar_ve_aralik(ortam):
    s, gun = ortam
    r = saat.saat(s, gun, gun, True)
    E = r["olaylar"]
    assert E and {e["s"] for e in E} >= {"mesaj", "takvim", "odak", "yer"}
    for e in E:
        assert set(e) <= IZINLI and e["s"] in SERIT and e["a"] <= e["b"]
        assert e["b"] >= f"{gun}T00:00" and e["a"] < (dt.date.fromisoformat(gun) + dt.timedelta(days=1)).isoformat()
    assert "GIZLI METIN" not in json.dumps(r, ensure_ascii=False)
    assert {e["k"] for e in E if e["s"] == "yer"} <= {"ev", "okul", "disari"}


def test_mesaj_sayisi_db_ile_tutarli(ortam):
    s, gun = ortam
    a = saat._yerel_ts(gun, "00:00")
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    with s.conn() as c:
        n = c.execute("SELECT count(*) FROM event WHERE kind = 'whatsapp' AND start_utc >= ? AND start_utc < ? "
                      "AND json_extract(payload, '$.chat_type') IN ('dm', 'group')", (iso(a), iso(a + 86400))).fetchone()[0]
    E = saat.saat(s, gun, gun, True)["olaylar"]
    assert sum(e["n"] for e in E if e["s"] == "mesaj") == n > 0


def test_saglik_wt_ve_cozulmemis_ad_yok(ortam):
    s, gun = ortam
    E = saat.saat(s, gun, gun, True)["olaylar"]
    T = [e["ad"] for e in E if e["s"] == "takvim"]
    assert "Matematik dersi" in T
    assert not any("doktor" in t or "[wt]" in t for t in T)
    lid = [e for e in E if e["s"] == "mesaj" and e["n"] == 30]
    assert lid and "kim" not in lid[0]                                    # adı çözülmemiş: sayı var, ad yok
    assert not any(e.get("kim") == "+EAA=" for e in E)


def test_en_cok_dort_gun(ortam):
    s, gun = ortam
    with pytest.raises(ValueError):
        saat.saat(s, "2025-01-01", "2025-01-08", True)


def test_yer_yalniz_kategori(tmp_path, monkeypatch):
    ara = tmp_path / "ara"
    ara.mkdir()
    (ara / "gps.tsv").write_text("2026-11-02\t08:00\tfoto\tev\t0.1\n2026-11-02\t09:00\tfoto\tkampus\t12.0\n"
                                 "2026-11-02\t09:40\tfoto\tkampus\t12.0\n2026-11-02\t19:00\tfoto\tistanbul\t5\n"
                                 "2026-11-02\t20:00\tfoto\tbilinmez\t5\n", encoding="utf-8")
    (ara / "ag.tsv").write_text("2026-11-02\t12\tweb-laptop\tokul\t40\n", encoding="utf-8")
    monkeypatch.setenv("CFV_KONUM", str(tmp_path))
    saat._yer_onb.clear()
    Y = saat.yer_gercek()
    assert [k for *_, k in Y] == ["ev", "okul", "disari"]
    assert all(isinstance(a, float) and b > a for a, b, _ in Y)
    assert Y[1][1] - Y[1][0] >= 3 * 3600                                   # 09:00 → 12:30+90 dk tek okul bloğu


def test_odak_ve_video_dosyadan(tmp_path, monkeypatch):
    wt_dir = tmp_path / "processed" / "worktrack"
    wt_dir.mkdir(parents=True)
    (wt_dir / "odak_bloklari.tsv").write_text(
        "tur\tgun\tbasla\tbitis\tsure_dk\taktif_dk\tbaskin\tdagitici_pay\tworkmode_ortusme_dk\thost\n"
        "tespit\t2026-11-02\t23:30\t00:20\t50\t48\tterminal\t0\t0\th\n"
        "workmode-tamam\t2026-11-03\t10:00\t11:00\t60\t55\teditor\t0\t0\th\n", encoding="utf-8")
    (wt_dir / "kategori_gunluk.tsv").write_text("gun\tkategori\tdk\n", encoding="utf-8")
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    O = saat.odak_gercek()
    assert [k for *_, k in O] == ["tespit", "workmode"] and O[0][1] - O[0][0] == 50 * 60   # gece yarısını aşan blok

    from cfv.sources import worktrack as wt
    t0 = saat._yerel_ts("2026-11-02", "21:00")
    satir = lambda a, b, cls, title: {"start": t0 + a * 60, "end": t0 + b * 60, "dur": (b - a) * 60,  # noqa: E731
                                      "class": cls, "title": title}
    monkeypatch.setattr(wt, "load", lambda *a, **k: {"hostlar": {"h": {"rows": [
        satir(0, 10, "firefox", "Bir video - YouTube"), satir(11, 20, "firefox", "Başka video - YouTube"),
        satir(20, 40, "code", "proje.py"), satir(50, 51, "mpv", "film.mkv")]}}})
    saat._video_onb.clear()
    V = saat.video_gercek()
    assert V == [(t0, t0 + 20 * 60)]                                       # birleşti; 1 dk'lık mpv elendi
    assert not any(isinstance(x, str) for v in V for x in v)              # başlık çıkmaz
