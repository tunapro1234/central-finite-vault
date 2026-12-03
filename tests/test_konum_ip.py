"""konum-ip: sshd + nginx logu → saatlik cihaz × IP sınıfı sayımı (cfv.konum_ip_cek), tazelik.

Tüm veri uydurma. IP'ler belgeleme blokları (203.0.113.0/24 = "ev", 198.51.100.0/24 = "mobil") ve herkese açık
DNS adresleri (DIGER); 192.0.2.0/24 = "okul".
"""

import datetime as dt
import json

import pytest

from cfv import konum_ip_cek as k

TR = dt.timezone(dt.timedelta(hours=3))
EV, OKUL, MOBIL, DIGER = "203.0.113.7", "192.0.2.15", "198.51.100.20", "1.1.1.1"
AYAR = {"ev": [EV + "/32"], "okul": ["192.0.2.0/24"], "mobil": ["198.51.100.0/24"]}
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Version/18.7 Mobile Safari"
IPHONE_ESKI = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile Safari"
LAPTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36"
HEADLESS = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/150.0 Safari/537.36"
WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/150.0 Safari/537.36"


def ayar(**kw):
    return k.Ayar.from_dict({**AYAR, **kw})


def t(d, h, m=0):
    return dt.datetime(2026, 11, d, h, m, tzinfo=TR)


def nginx_line(when: dt.datetime, ip, ua, user="-", offset="+0300"):
    tz = dt.timezone(dt.timedelta(hours=int(offset[:3]), minutes=int(offset[0] + offset[3:])))
    ts = when.astimezone(tz).strftime("%d/%b/%Y:%H:%M:%S ") + offset
    return f'{ip} - {user} [{ts}] "GET /ornek HTTP/2.0" 200 512 "-" "{ua}"\n'


def ssh_rec(when: dt.datetime, ip, user="tunapro"):
    return {"__REALTIME_TIMESTAMP": str(int(when.timestamp() * 1e6)),
            "MESSAGE": f"Accepted publickey for {user} from {ip} port 50000 ssh2: ED25519 SHA256:ornek"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    return tmp_path / "data" / "raw" / "konum-ip"


# ---- sınıf / ayar -------------------------------------------------------------------------------------------

def test_sinif():
    a = ayar()
    assert k.sinif(EV, a) == "EV" and k.sinif(OKUL, a) == "OKUL" and k.sinif(MOBIL, a) == "MOBIL"
    assert k.sinif(DIGER, a) == "DIGER" and k.sinif("2606:4700:4700::1111", a) == "DIGER"
    assert k.sinif("::ffff:" + OKUL, a) == "OKUL"
    for yerel in ("10.0.0.5", "192.168.1.2", "100.100.1.1", "127.0.0.1", "fe80::1%eth0", "bozuk", ""):
        assert k.sinif(yerel, a) is None


def test_ayar_ev_zorunlu_ve_dosya(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        k.Ayar.from_dict({"mobil": []})
    with pytest.raises(ValueError):
        k.Ayar.from_dict({"ev": [EV + "/32"]})                # okul da zorunlu
    monkeypatch.setenv("CFV_DATA", str(tmp_path / "data"))
    with pytest.raises(ValueError):
        k.load_config()
    assert k.main(["--dry-run"]) == 1                        # ayar yoksa hata, sessizce DIGER sayılmaz
    p = k.config_path()
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(AYAR))
    a = k.load_config()
    assert a.surum()["ev_ag"] == 1 and EV not in json.dumps(a.surum())


# ---- okuma -------------------------------------------------------------------------------------------------

def test_parse_ssh_ve_nginx():
    recs = [ssh_rec(t(10, 9), EV), {"__REALTIME_TIMESTAMP": "1", "MESSAGE": "Failed password for x"},
            {"MESSAGE": "Accepted publickey for tunapro from 1.2.3.4 port 1 ssh2"}]   # zamansız: atlanır
    assert k.parse_ssh(recs) == [(t(10, 9), "tunapro", EV)]
    video = (f'{DIGER} [10/Nov/2026:09:15:00 +0300] "GET /v HTTP/1.1" 200 "{IPHONE}" ref="-" xff="-" lang="-" '
             f'cf_ip="{EV}" country="TR"\n')
    lines = [nginx_line(t(10, 9), OKUL, LAPTOP, "tuna"), video, "bozuk satır\n", "\n"]
    recs, bad = k.parse_nginx(lines)
    assert bad == 1
    assert recs[0] == (t(10, 9), OKUL, "tuna", LAPTOP)
    assert recs[1][1:] == (EV, "-", IPHONE)                  # Cloudflare arkası: gerçek IP cf_ip
    utc = k.parse_nginx([nginx_line(t(10, 2, 30), EV, IPHONE, offset="+0000")])[0][0][0]
    assert utc.hour == 2 and utc.date() == dt.date(2026, 11, 10)   # yerel saate çevrilir


# ---- sayım kuralları ---------------------------------------------------------------------------------------

def test_sayim_kurallari():
    ssh = k.parse_ssh([ssh_rec(t(10, 9), EV), ssh_rec(t(10, 9, 15), EV), ssh_rec(t(10, 14), OKUL),
                       ssh_rec(t(10, 15), "100.101.1.1"), ssh_rec(t(10, 16), EV, user="baska")])
    nginx, _ = k.parse_nginx([
        nginx_line(t(10, 8), EV, IPHONE),                # iPhone evde → sayılır
        nginx_line(t(10, 8), EV, LAPTOP, "tuna"),        # laptop EV: sunucu trafiğinden ayrılamaz → atlanır
        nginx_line(t(10, 8), EV, HEADLESS),              # sunucu tarayıcısı → cihaz değil
        nginx_line(t(10, 14), OKUL, LAPTOP),             # laptop okulda → sayılır
        nginx_line(t(10, 20), DIGER, IPHONE),            # kimliksiz yabancı IP → atlanır
        nginx_line(t(10, 21), MOBIL, LAPTOP, "tuna"),    # basic-auth tuna, hotspot → sayılır
        nginx_line(t(10, 22), MOBIL, WIN, "tuna"),       # Windows UA: cihaz değil
        nginx_line(t(10, 23), OKUL, IPHONE_ESKI),        # başka iOS sürümü okulda → yalnız sayaç
        nginx_line(t(10, 23), "192.168.1.5", IPHONE),    # LAN → yerel
    ])
    c, st = k.count(ssh, nginx, ayar())
    assert dict(c) == {("2026-11-10", 9, "laptop-ssh", "EV"): 2, ("2026-11-10", 14, "laptop-ssh", "OKUL"): 1,
                       ("2026-11-10", 8, "iphone-nginx", "EV"): 1, ("2026-11-10", 14, "laptop-nginx", "OKUL"): 1,
                       ("2026-11-10", 21, "laptop-nginx", "MOBIL"): 1}
    s = st["2026-11-10"]
    assert s["ssh_yerel"] == 1 and s["ssh_baska_kullanici"] == 1 and s["laptop_nginx_ev_atlanan"] == 1
    assert s["nginx_kimliksiz_atlanan"] == 1 and s["iphone_diger_surum"] == 1 and s["nginx_yerel"] == 1


# ---- yazım ------------------------------------------------------------------------------------------------

def _run(root, ssh, nginx, today, **kw):
    s = k.parse_ssh(ssh)
    n, bad = k.parse_nginx(nginx)
    first_ssh = min((x[0] for x in s), default=None)
    first_ng = min((x[0] for x in n), default=None)
    return k.collect(s, kw.pop("ssh_first", first_ssh), n, bad, kw.pop("nginx_first", first_ng), ayar(),
                     root=root, today=today, **kw)


def _rows(root, day):
    lines = (root / day / "saatlik.tsv").read_text().splitlines()
    return lines[0], [ln.split("\t") for ln in lines[1:]]


def test_gunluk_yazim_append_only(root):
    ssh = [ssh_rec(t(10, 9), EV), ssh_rec(t(11, 10), OKUL), ssh_rec(t(12, 11), EV)]
    ng = [nginx_line(t(10, 9, 30), EV, IPHONE)]
    out = _run(root, ssh, ng, dt.date(2026, 11, 12), ssh_first=t(10, 0) - dt.timedelta(hours=5))
    # journal 9'unda başlıyor → 9 kısmi gün olarak yazılır; bugün (12) yazılmaz
    assert [y["tarih"] for y in out["yazilan"]] == ["2026-11-09", "2026-11-10", "2026-11-11"]
    assert out["yazilan"][0]["kapsam"]["ssh"] == "kismi"
    assert all((root / d / k.DONE).exists() for d in ("2026-11-09", "2026-11-10", "2026-11-11"))
    hdr, rows = _rows(root, "2026-11-10")
    assert hdr == "tarih\tsaat\tcihaz\tsinif\tistek"
    assert rows == [["2026-11-10", "09", "iphone-nginx", "EV", "1"], ["2026-11-10", "09", "laptop-ssh", "EV", "1"]]
    m = json.loads((root / "2026-11-10" / "manifest.json").read_text())
    assert m["kapsam"] == {"ssh": "tam", "nginx": "kismi"} and m["istek"]["laptop-ssh"] == 1
    assert m["sinif"]["EV"] == 2
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    # ertesi gün: aynı loglar + yeni satır; eski günler aynen kalır, yalnız yeni gün eklenir
    ssh.append(ssh_rec(t(12, 18), MOBIL))
    out = _run(root, ssh, ng, dt.date(2026, 11, 13), ssh_first=t(10, 0) - dt.timedelta(hours=5))
    assert [y["tarih"] for y in out["yazilan"]] == ["2026-11-12"] and out["zaten_var"] == 3
    assert all(p.read_bytes() == b for p, b in before.items())
    assert [r[3] for r in _rows(root, "2026-11-12")[1]] == ["EV", "MOBIL"]
    # loglar döndü (eski günler artık logda yok): var olan günlere dokunulmaz
    out = _run(root, [ssh_rec(t(13, 9), EV)], [], dt.date(2026, 11, 14))
    assert [y["tarih"] for y in out["yazilan"]] == ["2026-11-13"]
    assert all(p.read_bytes() == b for p, b in before.items())


def test_bos_gun_ve_kapsam(root):
    out = _run(root, [ssh_rec(t(10, 9), EV), ssh_rec(t(12, 9), EV)], [], dt.date(2026, 11, 13),
               ssh_first=t(10, 8))
    assert [y["tarih"] for y in out["yazilan"]] == ["2026-11-10", "2026-11-11", "2026-11-12"]
    hdr, rows = _rows(root, "2026-11-11")
    assert rows == []                                         # sinyal yok ≠ çekilmedi: klasör yine var
    m = {d: json.loads((root / d / "manifest.json").read_text())["kapsam"] for d in ("2026-11-10", "2026-11-11")}
    assert m["2026-11-10"] == {"ssh": "kismi", "nginx": "yok"} and m["2026-11-11"]["ssh"] == "tam"


def test_deneme_yazmaz_yarim_klasore_dokunmaz(root):
    out = _run(root, [ssh_rec(t(10, 9), EV)], [], dt.date(2026, 11, 11), dry_run=True)
    assert len(out["yazilan"]) == 1 and not root.exists()
    (root / "2026-11-10").mkdir(parents=True)                 # çökme kalıntısı (.tamam yok)
    (root / "2026-11-10" / "saatlik.tsv").write_text("yarim")
    out = _run(root, [ssh_rec(t(10, 9), EV)], [], dt.date(2026, 11, 11))
    assert out["yazilan"] == [] and out["zaten_var"] == 1
    assert (root / "2026-11-10" / "saatlik.tsv").read_text() == "yarim"


def test_ham_ip_yazilmaz(root):
    ssh = [ssh_rec(t(10, h), ip) for h, ip in ((9, EV), (12, OKUL), (18, MOBIL), (20, DIGER))]
    ng = [nginx_line(t(10, 10), EV, IPHONE), nginx_line(t(10, 13), OKUL, LAPTOP)]
    _run(root, ssh, ng, dt.date(2026, 11, 11))
    blob = "".join(p.read_text() for p in root.rglob("*") if p.is_file())
    for ip in (EV, OKUL, MOBIL, DIGER, "203.0.113", "198.51.100", "192.0.2"):
        assert ip not in blob
    assert {r[3] for r in _rows(root, "2026-11-10")[1]} == {"EV", "OKUL", "MOBIL", "DIGER"}


# ---- tazelik ------------------------------------------------------------------------------------------------

def test_tazelik_konum_ip(root, tmp_path):
    from akis import tazelik
    now = dt.datetime(2026, 11, 13, 9, tzinfo=dt.timezone.utc)
    assert tazelik._konum_ip(root, now)[1] == []             # ilk çekimden önce denetlenmez
    _run(root, [ssh_rec(t(11, 9), EV), ssh_rec(t(12, 9), EV)], [], dt.date(2026, 11, 13))
    assert tazelik._konum_ip(root, now)[1] == []
    p = dict(tazelik._konum_ip(root, now + dt.timedelta(days=2))[1])
    assert set(p) == {"konum-ip-cekim"}
    ng = [nginx_line(t(13, 10), OKUL, IPHONE_ESKI) for _ in range(30)]           # iOS güncellenmiş
    _run(root, [ssh_rec(t(13, 9), EV)], ng, dt.date(2026, 11, 14))
    p = dict(tazelik._konum_ip(root, now + dt.timedelta(days=1))[1])
    assert set(p) == {"konum-ip-iphone"}
