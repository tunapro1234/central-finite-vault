"""/zaman nabız şeritleri (/api/lanes): kova × (mesaj, foto, takvim, odak, video, yer). Yoğunlukla tutarlı, sağlık şeridi
yok, "kayıt yok" için kaynak başlangıçları, gerçek dosya okuyucusu yalnız istenen sütunları alır. Yalnız sentetik veri."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import pytest  # noqa: E402

from cfv_site import seritler, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    t = tmp_path_factory.mktemp("serit")
    synth.generate(t / "cfv.sqlite", scale=0.2, seed=3)
    return Store(t / "cfv.sqlite", Decisions(t / "dec.sqlite"), require_synthetic=True)


@pytest.mark.parametrize("step", ["day", "week", "month"])
def test_yogunlukla_tutarli(store, step):
    m = store.meta()
    L = seritler.lanes(store, m["first"], m["last"], step, True)
    D = store.density(m["first"], m["last"], step)
    assert L["step"] == step
    assert sum(b.get("mesaj", 0) for b in L["buckets"]) == sum(b.get("whatsapp", 0) for b in D["buckets"])
    assert sum(b.get("foto", 0) for b in L["buckets"]) == sum(b.get("photo", 0) for b in D["buckets"])
    izinli = {"d", "kod_ayrim", "ders", "kota", *seritler.SERITLER}
    assert all(set(b) <= izinli for b in L["buckets"])                    # uyku/kilo/kalori şeridi yok
    assert [b["d"] for b in L["buckets"]] == sorted(b["d"] for b in L["buckets"])
    assert all(set(b.get("yer", {})) <= {"okul", "ev", "disari"} for b in L["buckets"])


def test_kaynak_baslangiclari(store):
    m = store.meta()
    L = seritler.lanes(store, m["first"], m["last"], "month", True)
    K = L["kaynak"]
    assert set(K) == set(seritler.SERITLER)
    assert K["mesaj"] >= m["first"] and K["odak"] > K["mesaj"]               # PC izi sonradan başlar
    gunluk = [b for b in seritler.lanes(store, K["odak"], m["last"], "day", True)["buckets"] if b.get("odak")]
    assert gunluk and gunluk[0]["d"] >= K["odak"]


def test_gercek_okuyucu_yalniz_sayi(tmp_path, monkeypatch):
    v = tmp_path / "verim"
    v.mkdir()
    (v / "gunluk-verim.tsv").write_text("tarih\taktif_dk\todak_dk\tyer\tnot\n2026-11-02\t300\t180\tev\t\n"
                                        "2026-11-03\t20\t15\tokul\t\n")       # aktif < 60: odak sayılmaz
    wt = tmp_path / "data" / "processed" / "worktrack"
    wt.mkdir(parents=True)
    (wt / "kategori_gunluk.tsv").write_text("gun\tkategori\tdk\n2026-11-02\tvideo\t42.4\n2026-11-02\tsosyal\t30\n")
    k = tmp_path / "konum"
    k.mkdir()
    (k / "gunler.tsv").write_text("tarih\tgün\tkarar\tgüven\tkanıtlar\n2026-11-02\tPzt\tOKUL\tyüksek\tx\n"
                                  "2026-11-03\tSal\tBELİRSİZ\t-\t\n2026-11-04\tÇar\tDIŞARI\torta\t\n")
    ht = tmp_path / "data" / "processed" / "hackertune"
    ht.mkdir(parents=True)
    (ht / "oturumlar.tsv").write_text(
        "gun\tbaslangic\tbitis\tizlenen_dk\tarka_plan_dk\tkategori\tders\tmod\tcihaz\n"
        "2026-11-02\ta\tb\t20.4\t0.0\tvideo\t0\tvideo\tiphone\n"            # telefon videosu → video'ya eklenir
        "2026-11-02\ta\tb\t30\t10\tvideo-ders\t1\tvideo\tlinux\n"           # ders: ön plan 20 dk, odak'a katılmaz
        "2026-11-05\ta\tb\t9\t9\tvideo\t0\taudio\tiphone\n")               # tamamen arka plan → sayılmaz
    (ht / "oturumlar.tsv").write_text((ht / "oturumlar.tsv").read_text().replace("\tcihaz\n", "\tcihaz\ton_plan_dk\n")
                                      .replace("\tiphone\n", "\tiphone\t\n").replace("\tlinux\n", "\tlinux\t25\n"))
    # on_plan_dk varsa o kullanılır (ders 25), boşsa izlenen − arka plan
    (ht / "gunluk.tsv").write_text("gun\toturum\trejim\n2026-11-02\t2\t\n2026-11-04\t0\tyt-kota\n")
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CFV_VERIM", str(v))
    monkeypatch.setenv("CFV_KONUM", str(k))
    seritler._onbellek.clear()
    G = seritler.gunluk_gercek()
    assert G["2026-11-02"] == {"odak": 180, "video": 62, "ders": 25, "yer": "okul"}
    assert G["2026-11-04"] == {"yer": "disari", "kota": 1} and "2026-11-03" not in G and "2026-11-05" not in G


@pytest.mark.parametrize("step", ["day", "week"])
def test_iz_kisi_ve_grup(store, step):
    m = store.meta()
    M = store.model()
    cid = max((c for c in M.pday if c not in M.dugumsuz), key=lambda c: sum(n for *_, n in M.pday[c]))
    r = seritler.iz(store, "kisi", str(cid), m["first"], m["last"], step)
    assert r["ad"] == M.name[cid] and r["step"] == step
    assert sum(b["n"] for b in r["buckets"]) == sum(n for *_, n in M.pday[cid])
    assert all(set(b) <= {"d", "n", "mesaj", "foto", "diger"} for b in r["buckets"])
    assert all(b["n"] == b.get("mesaj", 0) + b.get("foto", 0) + b.get("diger", 0) for b in r["buckets"])
    jid = max(M.chat_day, key=lambda j: sum(n for _, n in M.chat_day[j]))
    g = seritler.iz(store, "grup", seritler.grup_kimligi(jid), m["first"], m["last"], step)
    assert g["ad"] == M.chat_name[jid] and sum(b["n"] for b in g["buckets"]) == sum(n for _, n in M.chat_day[jid])
    assert jid not in str(g)                                              # jid dışarı çıkmaz


def test_iz_bilinmeyen_ve_dugumsuz(store):
    M = store.model()
    assert seritler.iz(store, "kisi", "999999", "2020-01-01", "2030-01-01", "day") is None
    assert seritler.iz(store, "grup", "deadbeef0000", "2020-01-01", "2030-01-01", "day") is None
    assert seritler.iz(store, "baska", "1", "2020-01-01", "2030-01-01", "day") is None
    for c in M.dugumsuz:
        assert seritler.iz(store, "kisi", str(c), "2020-01-01", "2030-01-01", "day") is None


def test_iz_kalici_uid_ve_eski_kimlik(store, tmp_path, monkeypatch):
    """İz kalıcı uid ile açılır; eski tamsayı link de çalışır ve uid'yi döner; birleşen uid yenisine gider."""
    import sqlite3
    M = store.model()
    cid = max((c for c in M.pday if c not in M.dugumsuz), key=lambda c: sum(n for *_, n in M.pday[c]))
    uid = M.uid_of[cid]
    assert uid.startswith("k") and len(uid) == 11 and M.cid_of_uid[uid] == cid
    r = seritler.iz(store, "kisi", uid, "2020-01-01", "2030-01-01", "day")
    assert r["uid"] == uid and r["dugum"] == f"p:{cid}"
    eski = seritler.iz(store, "kisi", str(cid), "2020-01-01", "2030-01-01", "day")
    assert eski["uid"] == uid and eski["buckets"] == r["buckets"]
    assert seritler.iz(store, "kisi", "k0000000000", "2020-01-01", "2030-01-01", "day") is None
    assert seritler.iz(store, "kisi", "x'; drop", "2020-01-01", "2030-01-01", "day") is None
    k = tmp_path / "kimlik.sqlite"
    with sqlite3.connect(k) as c:
        c.execute("CREATE TABLE persons (uid TEXT PRIMARY KEY, ad TEXT, merged_into TEXT)")
        c.execute("INSERT INTO persons VALUES ('kaaaaaaaaaa', 'x', ?)", (uid,))
    monkeypatch.setenv("CFV_KIMLIK", str(k))
    assert seritler.iz(store, "kisi", "kaaaaaaaaaa", "2020-01-01", "2030-01-01", "day")["uid"] == uid
    w = store.window("2020-01-01", "2030-01-01")
    assert all(n["uid"] for n in w["nodes"] if n["type"] == "person")
    assert store.person(cid)["uid"] == uid


def test_kod_seridi_yalniz_sayi(tmp_path):
    """Kod şeridi: commit sayısı + insan/agent ayrımı (tag); commit başlığı / repo adı yanıtta yok."""
    import sqlite3
    synth.generate(tmp_path / "cfv.sqlite", scale=0.2, seed=3)
    with sqlite3.connect(tmp_path / "cfv.sqlite") as c:
        sid = c.execute("SELECT id FROM source LIMIT 1").fetchone()[0]
        for i, (gun, tag) in enumerate([("2024-03-04", "insan"), ("2024-03-04", "agent"), ("2024-03-04", "agent"),
                                        ("2024-03-06", "agent")]):
            eid = c.execute("INSERT INTO event (source_id, external_id, kind, start_utc, local_date, title, payload) "
                            "VALUES (?, ?, 'commit', ?, ?, 'gizli-repo: gizli mesaj', '{\"repo\": \"gizli-repo\"}')",
                            (sid, f"c{i}", gun + "T10:00:00Z", gun)).lastrowid
            c.executemany("INSERT INTO tag VALUES (?, ?)", [(eid, "kod"), (eid, tag)])
    st = Store(tmp_path / "cfv.sqlite", Decisions(tmp_path / "dec.sqlite"), require_synthetic=True)
    L = seritler.lanes(st, "2024-03-01", "2024-03-10", "day", True)
    K = {b["d"]: b for b in L["buckets"] if b.get("kod")}
    assert K["2024-03-04"]["kod"] == 3 and K["2024-03-04"]["kod_ayrim"] == {"insan": 1, "agent": 2}
    assert K["2024-03-06"]["kod"] == 1 and K["2024-03-06"]["kod_ayrim"] == {"agent": 1}
    w = seritler.lanes(st, "2024-03-01", "2024-03-10", "week", True)
    assert sum(b.get("kod", 0) for b in w["buckets"]) == 4
    assert "gizli" not in str(L) and "gizli" not in str(st.density("2024-03-01", "2024-03-10"))
    assert seritler.lanes(st, "2024-01-01", "2024-12-31", "month", True)["kaynak"]["kod"] == "2024-03-04"
