"""telefon-dns: worktrack-pano kopyası (cfv.telefon_dns_cek) + alan adı → uygulama olayları (cfv.sources.telefon_dns).

Tüm veri uydurma; alan adları genel hizmetler, sayılar rastgele.
"""

import datetime as dt
import gzip
import json
import sqlite3
import stat

import pytest

from cfv import db
from cfv import telefon_dns_cek as cek
from cfv.sources import telefon_dns as td


def pano(gun, cihazlar, *, uretim="2026-01-03T00:05:00", dk5=None, gurultu=None):
    d = {"tarih": gun, "uretim": uretim, "olcu": "temas", "cihazlar": cihazlar,
         "gurultu": gurultu or {}, "etiketsiz_ip": {}}
    if dk5 is not None:
        d["dk5"] = dk5
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    src = tmp_path / "pano"
    src.mkdir()
    return src, tmp_path / "data" / "raw" / "telefon-dns"


def yaz(src, doc):
    (src / f"{doc['tarih']}.json").write_text(json.dumps(doc))


def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(db.schema_sql())
    return c


# ---- sınıf ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ad,beklenen", [
    ("instagram.com", ("uygulama", "instagram")),
    ("scontent.cdninstagram.com", ("uygulama", "instagram")),
    ("rr3---sn-ornek.googlevideo.com", ("uygulama", "youtube")),
    ("mmg.whatsapp.net", ("uygulama", "whatsapp")),
    ("getirapi.com", ("uygulama", "getir")),
    ("twimg.com", ("uygulama", "x")),
    ("redd.it", ("uygulama", "reddit")),
    ("denizbank.com", ("uygulama", "denizbank")),
    ("fbcdn.net", ("ortak", "fbcdn.net")),
    ("aaplimg.com", ("arka", None)),
    ("app-measurement.com", ("arka", None)),
    ("google.com", ("arka", None)),
    ("ornek-bilinmeyen.example", ("bilinmeyen", None)),
    ("notinstagram.com", ("bilinmeyen", None)),
])
def test_sinif(ad, beklenen):
    assert td.sinif(ad) == beklenen


def test_ortak_cdn_eslik_eden_uygulamaya():
    apps, arka, bil = td.ata({"instagram.com": 5, "fbcdn.net": 3, "aaplimg.com": 7, "x-ornek.example": 1})
    assert apps["instagram"] == {"instagram.com": 5, "fbcdn.net": 3}
    assert arka == 7 and bil == {"x-ornek.example": 1}
    apps, arka, _ = td.ata({"fbcdn.net": 3})
    assert apps == {} and arka == 3


# ---- kopya ------------------------------------------------------------------------------------------------

def test_kopya_append_only_ve_izinler(env):
    src, root = env
    yaz(src, pano("2026-01-01", {"telefon": {"instagram.com": {"9": 2}}}))
    yaz(src, pano("2026-01-02", {"telefon": {"instagram.com": {"9": 2}}}))  # bugün: alınmaz
    (src / "notlar.txt").write_text("x")
    st = cek.collect(src, root, today=dt.date(2026, 1, 2))
    assert (st["yeni"], st["bugun_atlandi"]) == (1, 1)
    files = list((root / "2026-01-01").glob("pano-*.json.gz"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "2026-01-01").stat().st_mode) == 0o700
    assert json.loads(gzip.decompress(files[0].read_bytes()))["tarih"] == "2026-01-01"
    # aynı içerik → yazılmaz; sahibi yeniden üretirse → yeni dosya, eskisi kalır
    assert cek.collect(src, root, today=dt.date(2026, 1, 2))["ayni"] == 1
    yaz(src, pano("2026-01-01", {"telefon": {"instagram.com": {"9": 2}}}, uretim="2026-01-04T10:00:00"))
    assert cek.collect(src, root, today=dt.date(2026, 1, 5))["yeni"] == 2
    assert len(list((root / "2026-01-01").glob("pano-*.json.gz"))) == 2


def test_kopya_bozuk_atlanir(env):
    src, root = env
    (src / "2026-01-01.json").write_text("{bozuk")
    st = cek.collect(src, root, today=dt.date(2026, 2, 1))
    assert st["bozuk"] == 1 and not root.exists()


# ---- ingest -----------------------------------------------------------------------------------------------

def test_saatlik_olaylar(env):
    src, root = env
    yaz(src, pano("2026-01-01", {
        "telefon": {"instagram.com": {"21": 10}, "fbcdn.net": {"21": 4, "22": 2}, "googlevideo.com": {"22": 30},
                    "aaplimg.com": {"21": 50}, "ornek.example": {"22": 1}},
        "laptop": {"github.com": {"10": 3}}}, gurultu={"telefon": {"21": 9}}))
    cek.collect(src, root, today=dt.date(2026, 2, 1))
    c = conn()
    st = td.ingest(c, root)
    assert st["telefon-uygulama"] == 2 and st["saatlik_gun"] == 1
    rows = c.execute("SELECT external_id, start_utc, end_utc, time_quality, payload FROM event "
                     "WHERE kind='telefon-uygulama' ORDER BY start_utc").fetchall()
    assert [r[0] for r in rows] == ["2026-01-01T21:00:instagram", "2026-01-01T22:00:youtube"]
    assert rows[0][1:4] == ("2026-01-01T18:00:00Z", "2026-01-01T19:00:00Z", "approx")
    p = json.loads(rows[0][4])
    assert p["sorgu"] == 14 and p["pencere_dk"] == 60 and "yaklaşık" in p["not"]
    gun = json.loads(c.execute("SELECT payload FROM event WHERE kind='telefon-dns-gun'").fetchone()[0])
    assert gun["arka_plan_sorgu"] == 52  # aaplimg 50 + yalnız kalan fbcdn 2
    assert gun["reklam_listesi_sorgu"] == 9 and gun["eslenmemis"] == {"ornek.example": 1}
    assert "github" not in gun["uygulama_sorgu"]  # laptop alınmaz


def test_dk5_varsa_ve_en_yeni_uretim(env):
    src, root = env
    yaz(src, pano("2026-01-01", {"telefon": {"getir.com": {"12": 3}}}))
    cek.collect(src, root, today=dt.date(2026, 2, 1))
    yaz(src, pano("2026-01-01", {"telefon": {"getir.com": {"12": 3}}}, uretim="2026-01-05T09:00:00",
                  dk5={"telefon": {"getir.com": {"12:05": 1, "12:15": 2}}}))
    cek.collect(src, root, today=dt.date(2026, 2, 1))
    c = conn()
    st = td.ingest(c, root)
    assert st["dk5_gun"] == 1 and st["kopya"] == 2
    rows = c.execute("SELECT external_id, end_utc FROM event WHERE kind='telefon-uygulama' "
                     "ORDER BY start_utc").fetchall()
    assert rows == [("2026-01-01T12:05:getir", "2026-01-01T09:10:00Z"),
                    ("2026-01-01T12:15:getir", "2026-01-01T09:20:00Z")]


def test_telefonsuz_ham_veri_yok_sayilir(env):
    src, root = env
    yaz(src, pano("2026-01-01", {"laptop": {"github.com": {"10": 3}}}))
    cek.collect(src, root, today=dt.date(2026, 2, 1))
    with pytest.raises(FileNotFoundError):
        td.ingest(conn(), root)
