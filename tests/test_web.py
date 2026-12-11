"""cfv-site testleri — tamamen SENTETİK veri (cfv_site.synth)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "site"))  # cfv_site (pyproject dışı)

import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import pytest

from cfv_site import auth as authmod
from cfv_site import match, synth
from cfv_site.data import Store
from cfv_site.decisions import Decisions, ordered
from cfv_site.server import App, make_handler

PW = "test-sifresi-uzun-ve-sentetik-123"


@pytest.fixture(scope="module")
def dbfile(tmp_path_factory):
    p = tmp_path_factory.mktemp("cfv") / "cfv.sqlite"
    synth.generate(p, scale=0.3, seed=3)
    return p


@pytest.fixture
def store(dbfile, tmp_path):
    # sentetik şart açık: oturumlu "/" gerçek dosyalara (data/ → gerçek veri) hiç bakmaz
    return Store(dbfile, Decisions(tmp_path / "decisions.sqlite"), require_synthetic=True)


# ------------------------------------------------------------------ eşleşme
def test_norm_name_turkish():
    assert match.norm_name("İREM Işık") == match.norm_name("irem ışık") == "irem isik"
    assert match.norm_name("Çağla 🌸") == "cagla"


def test_phone_digits():
    assert match.phone_digits("900001112233@s.whatsapp.net") == "900001112233"
    assert match.phone_digits("+90 000 111 22 33") == "900001112233"
    assert match.phone_digits("123456789-1600000000@g.us") is None


def _al(sk, alias, name, pid):
    return match.Alias((sk, alias), pid, name, match.norm_name(name))


def test_different_blocks_transitive_merge():
    a = _al("contacts", "+900001112233", "Aslı Kaya", 1)
    b = _al("whatsapp", "900001112233@s.whatsapp.net", "Aslı Kaya", 2)
    c = _al("iphone-photos", "U1", "Aslı Kaya", 3)
    aliases = {x.key: x for x in (a, b, c)}
    cands = match.compute_candidates(aliases)
    methods = {(x.a, x.b): x.method for x in cands}
    assert methods[match._pair(a.key, b.key)] == "contacts_phone"
    # Tuna: foto yüzü rehberdeki kişi değil → telefonla otomatik birleşen WhatsApp üzerinden de birleşmemeli
    eff = {match._pair(a.key, c.key): {"id": 1, "verdict": "different"}}
    r = match.build(aliases, cands, eff)
    assert r["group_of"][a.key] == r["group_of"][b.key]
    assert r["group_of"][c.key] != r["group_of"][a.key]
    assert r["status"][match._pair(b.key, c.key)] in ("pending", "blocked")


# ------------------------------------------------------------------ kararlar
def test_decisions_never_delete(tmp_path):
    d = Decisions(tmp_path / "d.sqlite")
    a, b = ("contacts", "+1"), ("whatsapp", "1@s")
    i1 = d.add(a, b, "same")
    i2 = d.add(b, a, "different")  # sıra fark etmez, öncekini geri alınmış sayar
    assert list(d.effective().values())[0]["id"] == i2
    assert d.undo(i2)
    assert d.effective() == {}
    rows = d.all()
    assert [r["id"] for r in rows] == [i1, i2] and all(r["undone_at"] for r in rows)
    assert (tmp_path / "d.sqlite").stat().st_mode & 0o777 == 0o600


def test_decision_survives_regenerated_db(dbfile, tmp_path):
    """Kararlar alias'a bağlı: DB baştan üretilse de (person.id'ler değişse de) geçerli kalır."""
    dec = Decisions(tmp_path / "d.sqlite")
    s1 = Store(dbfile, dec)
    item = s1.matches("pending")["items"][0]
    a, b = (item["a"]["kind"], item["a"]["alias"]), (item["b"]["kind"], item["b"]["alias"])
    s1.decide(a, b, "same")
    db2 = tmp_path / "again.sqlite"
    synth.generate(db2, scale=0.3, seed=3)
    m2 = Store(db2, dec).model()
    assert m2.canon_of_key[a] == m2.canon_of_key[b]


# ------------------------------------------------------------------ veri
def test_window_and_person(store):
    meta = store.meta()
    assert meta["synthetic"] and meta["first"] <= meta["last"]
    w = store.window("2024-01-01", "2024-12-31")
    types = {n["type"] for n in w["nodes"]}
    assert {"person", "calendar", "photos"} <= types
    ids = {n["id"] for n in w["nodes"]}
    assert all(l["s"] in ids and l["t"] in ids for l in w["links"])
    pid = int(next(n for n in w["nodes"] if n["type"] == "person")["id"][2:])
    p = store.person(pid)
    assert p["name"] and p["aliases"] and p["weeks"]


def test_link_and_split(store):
    m = store.model()
    singles = [c for c, keys in m.members.items() if len(keys) == 1][:2]
    did = store.link_people(*singles)
    m2 = store.model()
    assert m2.canon_of_key[m.members[singles[0]][0]] == m2.canon_of_key[m.members[singles[1]][0]]
    store.decisions.undo(did)
    m3 = store.model()
    assert m3.canon_of_key[m.members[singles[0]][0]] != m3.canon_of_key[m.members[singles[1]][0]]


# ------------------------------------------------------------------ giriş
def test_password_hash_and_sessions(tmp_path):
    a = authmod.Auth(tmp_path / "st")
    with pytest.raises(ValueError):
        a.set_password("kisa")
    a.set_password(PW)
    assert PW not in (tmp_path / "st" / "password").read_text()
    assert (tmp_path / "st" / "password").stat().st_mode & 0o777 == 0o600
    tok = a.login("1.2.3.4", PW)
    assert tok and a.valid(tok)
    a.set_password(PW + "x")  # şifre değişince eski oturum düşer
    assert not a.valid(tok)


def test_lockout(tmp_path):
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    for _ in range(authmod.IP_FAILS):
        assert a.login("9.9.9.9", "yanlis") is None
    assert a.locked("9.9.9.9")
    assert a.login("9.9.9.9", PW) is None  # kilitliyken doğru şifre de olmaz
    assert a.login("8.8.8.8", PW)  # başka IP etkilenmez



def test_unconfigured_auth_rejects_everything(tmp_path, monkeypatch):
    st = tmp_path / "durum"
    monkeypatch.setenv("CFV_SITE_STATE", str(st))  # varsayılan kök env'den gelsin, gerçek /var/lib'e değil
    a = authmod.Auth()
    assert a.root == st and not a.configured()
    for pw in ("", " ", PW, "x" * 2000):
        assert a.login("1.2.3.4", pw) is None
    assert not a.pw_file.exists()  # giriş denemesi şifre koymaz (ilk gelen şifreyi belirlemez)
    assert not a.locked("1.2.3.4")  # ayarlanmamışken deneme sayılmaz bile
    st.mkdir()
    for junk in ("", "\n", "   \n"):  # boş / yalnız boşluk özet dosyası = ayarlanmamış
        a.pw_file.write_text(junk)
        assert not a.configured()
        assert a.login("1.2.3.4", "") is None and a.login("1.2.3.4", PW) is None


def test_empty_password_never_matches(tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_STATE", str(tmp_path / "durum"))
    assert not authmod.check_hash("", authmod.make_hash(""))
    assert not authmod.check_hash(PW, "")
    a = authmod.Auth()
    a.set_password(PW)
    assert a.login("1.2.3.4", "") is None
    # dosyaya elle boş şifrenin özeti yazılmış olsa bile boş şifre girmez
    a.pw_file.write_text(authmod.make_hash("") + "\n")
    assert a.configured()
    assert a.login("5.6.7.8", "") is None
    assert a.login("5.6.7.8", PW) is None


# ------------------------------------------------------------------ HTTP
@pytest.fixture
def server(store, tmp_path, monkeypatch):
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "yok.jsonl"))   # /saglik gerçek yola hiç bakmasın
    monkeypatch.setenv("CFV_SITE_UYKU", str(tmp_path / "yok.tsv"))
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    app = App(store, a)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    port = httpd.server_address[1]
    app.origins = {f"http://127.0.0.1:{port}"}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield port
    httpd.shutdown()


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


PROTECTED = ["/", "/index.html", "/static/app.js", "/static/style.css", "/static/d3-force.bundle.min.js",
             "/api/meta", "/api/window?from=2024-01-01&to=2024-02-01", "/api/density?from=2024-01-01&to=2024-02-01",
             "/api/lanes?from=2024-01-01&to=2024-02-01&step=week", "/api/saat?from=2024-01-01&to=2024-01-02",
             "/api/iz?tur=kisi&id=1&from=2024-01-01&to=2024-02-01", "/api/donemler",
             "/api/person/1", "/api/thumb/1", "/api/photos?from=2024-01-01&to=2024-02-01",
             "/api/matches", "/api/kuyruk", "/api/kuyruk?tur=yuz", "/api/kirpik/S001/1.jpg", "/api/search?q=a", "/api/event/1", "/saglik", "/saglik?gun=30", "/static/saglik.css",
             "/zaman", "/static/ozet.css", "/static/ozet.js", "/api/ozet/bugun", "/api/ozet/gun?g=2024-01-02", "/ayrinti/bugun-model-vs-ben.html", "/ayrinti/boyle-devam-edersen.html",
             "/veri", "/?eski=1", "/hafta", "/kesif", "/gun/2024-01-02", "/api/kokpit", "/api/simdi",
             "/static/kokpit.js", "/static/kokpit.css", "/static/bicim.js", "/static/vendor/number-flow-0.6.2.min.js",
             "/olmayan"]   # /olmayan SON kalır (test_login_flow PROTECTED[:-1])
# giriş sayfasının stili oturumsuz açılır (veri içermez)
ACIK = ["/static/tokens.css", "/static/temel.css", "/static/favicon.svg", "/static/font/hanken-grotesk-latin.woff2",
        "/static/font/hanken-grotesk-latin-ext.woff2"]


def test_nothing_without_session(server):
    for p in PROTECTED:
        r, data = req(server, "GET", p)
        assert r.status in (303, 401), p
        assert len(data) < 40, p
        assert r.getheader("X-Robots-Tag") is None  # nginx ekler (çift başlık olmasın)
    for p in ACIK:
        r, data = req(server, "GET", p)
        assert r.status == 200 and len(data) > 100, p
    assert req(server, "GET", "/static/../server.py")[0].status in (303, 401, 404)
    r, data = req(server, "GET", "/robots.txt")
    assert b"Disallow: /" in data
    # sahte çerez
    r, _ = req(server, "GET", "/api/meta", headers={"Cookie": f"{authmod.COOKIE}=uydurma"})
    assert r.status == 401


def login(port, pw=PW, origin=None):
    origin = origin or f"http://127.0.0.1:{port}"
    return req(port, "POST", "/login", urlencode({"password": pw}),
               {"Origin": origin, "Content-Type": "application/x-www-form-urlencoded"})



@pytest.fixture
def bare_server(store, tmp_path, monkeypatch):
    """Şifresi AYARLANMAMIŞ sunucu; durum dizini env ile geçici dizinde."""
    monkeypatch.setenv("CFV_SITE_STATE", str(tmp_path / "bos-durum"))
    app = App(store, authmod.Auth())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    port = httpd.server_address[1]
    app.origins = {f"http://127.0.0.1:{port}"}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield port, app.auth
    httpd.shutdown()


def test_unconfigured_login_rejected_over_http(bare_server):
    port, a = bare_server
    assert req(port, "GET", "/login")[0].status == 503
    for pw in (PW, "", "a" * 64):
        r, data = login(port, pw=pw)
        assert r.status == 503 and not r.getheader("Set-Cookie") and "Şifre ayarlanmamış".encode() in data, pw
    # gövde hiç ayrıştırılmadan reddedilir: bozuk gövde de aynı 503
    hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/x-www-form-urlencoded"}
    r, _ = req(port, "POST", "/login", b"\xff\xfe%%%password", hdr)
    assert r.status == 503 and not r.getheader("Set-Cookie")
    # HTTP'den şifre koyan bir yol yok (first-request-sets-password / setup ucu)
    for path in ("/setup", "/set-password", "/api/password", "/api/setup", "/register", "/login/setup"):
        r, _ = req(port, "POST", path, urlencode({"password": PW, "password2": PW}), hdr)
        assert r.status in (401, 403, 404, 503), path
    assert not a.pw_file.exists() and not a.configured()
    assert req(port, "GET", "/api/meta", headers={"Cookie": f"{authmod.COOKIE}=uydurma"})[0].status == 401


def test_empty_password_rejected_over_http(server):
    r, _ = login(server, pw="")
    assert r.status == 303 and r.getheader("Location").endswith("e=1") and not r.getheader("Set-Cookie")


def test_login_flow(server):
    r, _ = login(server, origin="https://evil.test")
    assert r.status == 403
    r, _ = login(server, pw="yanlis")
    assert r.status == 303 and r.getheader("Location").endswith("e=1") and not r.getheader("Set-Cookie")
    r, _ = login(server)
    sc = r.getheader("Set-Cookie")
    for flag in ("HttpOnly", "Secure", "SameSite=Lax", "Path=/"):
        assert flag in sc
    assert sc.startswith(authmod.COOKIE + "=")
    cookie = sc.split(";")[0]
    for p in PROTECTED[:-1]:
        if "person/1" in p or "event/1" in p or "thumb/1" in p:
            continue
        r2, _ = req(server, "GET", p, headers={"Cookie": cookie})
        assert r2.status == 200, p
    r2, body = req(server, "GET", "/api/window?from=2024-01-01&to=2024-06-30", headers={"Cookie": cookie})
    assert json.loads(body)["nodes"]
    # POST karar: Origin'siz ret, Origin'li kabul
    m = json.loads(req(server, "GET", "/api/matches", headers={"Cookie": cookie})[1])["items"][0]
    body = json.dumps({"a": m["a"], "b": m["b"], "verdict": "same"})
    r3, _ = req(server, "POST", "/api/decision", body, {"Cookie": cookie, "Content-Type": "application/json"})
    assert r3.status == 403
    r3, d = req(server, "POST", "/api/decision", body, {"Cookie": cookie, "Content-Type": "application/json",
                                                        "Origin": f"http://127.0.0.1:{server}"})
    assert r3.status == 200 and json.loads(d)["id"]
    # çıkış → oturum düşer
    req(server, "POST", "/logout", "", {"Cookie": cookie, "Origin": f"http://127.0.0.1:{server}"})
    assert req(server, "GET", "/api/meta", headers={"Cookie": cookie})[0].status == 401


def test_require_synthetic_refuses_real_db(tmp_path):
    """Yayındaki site yalnız sentetik veri sunar: meta.synthetic yoksa model kurulmaz."""
    from cfv import db as cdb
    from cfv_site.data import NotSynthetic
    real = cdb.init_db(tmp_path / "gercek.sqlite")
    s = Store(real, Decisions(tmp_path / "d.sqlite"), require_synthetic=True)
    with pytest.raises(NotSynthetic):
        s.model()


def test_require_synthetic_accepts_synth(dbfile, tmp_path):
    assert Store(dbfile, Decisions(tmp_path / "d.sqlite"), require_synthetic=True).meta()["synthetic"]


def test_ready_preview_used(tmp_path, monkeypatch):
    from cfv_site import server as srv
    monkeypatch.setenv("CFV_DATA", str(tmp_path))
    small = tmp_path / "processed" / "photos" / "small"
    small.mkdir(parents=True)
    (small / "ABCDEF12-3456.jpg").write_bytes(b"\xff\xd8jpg")
    assert srv.ready_preview("ABCDEF12-3456", 240) == small / "ABCDEF12-3456.jpg"
    assert srv.ready_preview("ABCDEF12-3456", 720) is None       # 768'lik yok → üretilecek
    assert srv.ready_preview("../../etc/passwd", 240) is None    # yol dolaşma yok


# ------------------------------------------------------------------ SMS modülü (KULLANILMIYOR, server-sms'e geçti)
from cfv_site import sms as smsmod  # noqa: E402

OTP = ["Doğrulama kodunuz: 482913", "Your verification code is 123456", "G-482913 Google doğrulama kodunuzdur.",
       "ŞİFRENİZ 5521", "OTP 12345678 ile işlemi onaylayın", "482913", "G-4829", "123 456 is your code",
       "Parola: 90817 (kimseyle paylaşmayın)", "ONAY KODU 7788"]
NOT_OTP = ["Yarın 1430'da buluşalım mı?", "Kargonuz yola çıktı, takip no 1234567890", "Toplantı onaylandı",
           "Kod yazmayı bitirdim, akşam bakarız", "Merhaba, nasılsın?", "Fatura tutarı 245,90 TL"]


def test_otp_rule():
    for t in OTP:
        assert smsmod.is_otp(t), t
    for t in NOT_OTP:
        assert not smsmod.is_otp(t), t


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def _rows(d):
    return [json.loads(l) for f in sorted(d.glob("*.jsonl")) for l in f.read_text().splitlines()]


def test_sms_ingest_dedup_otp_reload(tmp_path):
    st, out, clk = tmp_path / "st", tmp_path / "sms", Clock()
    out.mkdir()
    s = smsmod.SmsIngest(st, out, clk)
    msg = {"sender": "+900001112233", "text": "Akşam  yemeğe gel", "received_at": "2026-11-09 21:00"}
    assert s.ingest(msg) == "yazildi"
    assert s.ingest({**msg, "text": " Akşam yemeğe gel "}) == "tekrar"   # boşluk farkı aynı mesaj
    clk.t += 9 * 60
    assert s.ingest(msg) == "tekrar"
    assert s.ingest({**msg, "sender": "+900009998877"}) == "yazildi"     # başka gönderen
    assert s.ingest({"sender": "Banka", "text": OTP[0]}) == "otp"
    assert s.ingest({"sender": "Banka", "text": OTP[0]}) == "otp"
    rows = _rows(out)
    assert len(rows) == 2 and all(OTP[0] not in json.dumps(r, ensure_ascii=False) for r in rows)
    assert set(rows[0]) == {"received_at", "sender", "text", "alindi_utc"}
    assert json.loads((st / "sms-otp-count.json").read_text()) == {smsmod._month(clk.t): 1}
    f = next(out.glob("*.jsonl"))
    assert f.stat().st_mode & 0o777 == 0o600
    # yeniden başlatma: dosyadan yüklenir, 10 dk dolmadan tekrar yazılmaz
    clk.t += 60
    s2 = smsmod.SmsIngest(st, out, clk)
    assert s2.ingest({**msg, "sender": "+900009998877"}) == "tekrar"
    clk.t += 11 * 60
    assert s2.ingest({**msg, "sender": "+900009998877"}) == "yazildi"
    assert len(_rows(out)) == 3
    for bad in ([], {"text": "x"}, {"sender": "", "text": "x"}, {"sender": "a", "text": 5},
                {"sender": "a", "text": "x", "received_at": {"a": 1}}):
        with pytest.raises(ValueError):
            s2.ingest(bad)


@pytest.fixture
def sms_server(store, tmp_path):
    out = tmp_path / "sms"
    out.mkdir()
    s = smsmod.SmsIngest(tmp_path / "st", out)
    app = App(store, authmod.Auth(tmp_path / "st"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], s, out
    httpd.shutdown()


@pytest.mark.skip(reason="SMS işi server-sms'e geçti; /ingest/sms cfv-site'a bağlı değil")
def test_sms_http(sms_server, capsys):
    port, s, out = sms_server
    body = json.dumps({"sender": "+900001112233", "text": "gizli-sentetik-metin", "received_at": "dün"})
    hdr = {"Content-Type": "application/json"}
    r, d = req(port, "POST", "/ingest/sms", body, {**hdr, "Authorization": "Bearer x"})
    assert r.status == 503                                            # token dosyası yok → KAPALI
    tok = s.new_token()
    assert tok not in (tmp := s.token_file.read_text()) and len(tmp.strip()) == 64
    assert s.token_file.stat().st_mode & 0o777 == 0o600
    for auth in (None, "Bearer yanlis", tok, "Basic " + tok):
        r, _ = req(port, "POST", "/ingest/sms", body, {**hdr, **({"Authorization": auth} if auth else {})})
        assert r.status == 401, auth
    ok = {**hdr, "Authorization": f"Bearer {tok}"}
    r, d = req(port, "POST", "/ingest/sms", body, ok)                 # Origin yok, çerez yok: kabul
    assert r.status == 200 and json.loads(d) == {"ok": True, "durum": "yazildi"}
    r, d = req(port, "POST", "/ingest/sms", body, ok)
    assert r.status == 200 and json.loads(d)["durum"] == "tekrar"
    r, _ = req(port, "POST", "/ingest/sms", "bozuk{", ok)
    assert r.status == 400
    assert len(_rows(out)) == 1
    # uç site verisine kapı açmaz
    assert req(port, "GET", "/api/meta", headers={"Authorization": f"Bearer {tok}"})[0].status == 401
    log = capsys.readouterr().err
    assert "/ingest/sms 200" in log and "gizli-sentetik-metin" not in log and tok not in log and "900001112233" not in log


def test_saglik_http(server, store, tmp_path, monkeypatch):
    from cfv_site import saglik
    saglik.sentetik_uret(tmp_path / "sg", seed=5)
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "sg" / "diet.jsonl"))
    monkeypatch.setenv("CFV_SITE_UYKU", str(tmp_path / "sg" / "uyku.tsv"))
    assert req(server, "GET", "/saglik")[0].status == 401                       # girişsiz: veri yok
    assert req(server, "GET", "/saglik", headers={"Accept": "text/html"})[0].status == 303   # tarayıcı → /login
    cookie = login(server)[0].getheader("Set-Cookie").split(";")[0]
    r, body = req(server, "GET", "/saglik?gun=30", headers={"Cookie": cookie})
    assert r.status == 200 and "Kilo" in body.decode() and "<script" not in body.decode()
    assert "no-store" in r.getheader("Cache-Control") and "style-src 'self'" in r.getheader("Content-Security-Policy")
    # sentetik şartı açık + işaretsiz (gerçek gibi) dosya → 503, gövdede veri yok
    (tmp_path / "gercek.jsonl").write_text('{"tip": "tarti", "tarih": "2030-01-01", "kg": 80, "kosul": "standart"}\n')
    monkeypatch.setenv("CFV_SITE_DIET", str(tmp_path / "gercek.jsonl"))
    monkeypatch.setattr(store, "require_synthetic", True)
    r, body = req(server, "GET", "/saglik", headers={"Cookie": cookie})
    assert r.status == 503 and b"80" not in body


def test_ozet_http(server):
    cookie = login(server)[0].getheader("Set-Cookie").split(";")[0]
    # yeni Bugün (kokpit): tek modül betik, nonce'lu CSP (NumberFlow gölge stili), satır içi betik yok
    r, body = req(server, "GET", "/", headers={"Cookie": cookie})
    t = body.decode()
    assert r.status == 200 and "örnek veri" in t.lower() and "no-store" in r.getheader("Cache-Control")
    assert re.findall(r"<script[^>]*>", t) == ['<script type="module" src="/static/kokpit.js">']
    csp = r.getheader("Content-Security-Policy")
    nonce = re.search(r'data-nonce="([^"]+)"', t).group(1)
    assert f"'nonce-{nonce}'" in csp and "script-src 'self'" in csp and "unsafe-eval" not in csp
    assert "style-src-attr 'unsafe-inline'" in csp and "script-src 'self';" in csp
    for sekme in ('href="/"', 'href="/hafta"', 'href="/kesif"', 'href="/saglik"'):
        assert sekme in t
    # eski Özet ?eski=1 ile açık
    r, body = req(server, "GET", "/?eski=1", headers={"Cookie": cookie})
    t = body.decode()
    assert r.status == 200 and "örnek veri" in t and "no-store" in r.getheader("Cache-Control")
    # yalnız iki script: çalışmayan JSON veri bloğu + dış /static/ozet.js (satır içi çalıştırılabilir kod yok)
    etiketler = re.findall(r"<script[^>]*>", t)
    assert sorted(etiketler) == ['<script src="/static/ozet.js" defer>', '<script type="application/json" id="ozet-veri">']
    csp = r.getheader("Content-Security-Policy")
    assert "style-src 'self'" in csp and "script-src 'self'" in csp and "unsafe-inline" not in csp
    r, body = req(server, "GET", "/zaman", headers={"Cookie": cookie})
    assert r.status == 200 and b"app.js" in body and b'class="ust-cubuk"' in body
    for p in ("/hafta", "/kesif"):
        r, body = req(server, "GET", p, headers={"Cookie": cookie})
        assert r.status == 200 and b'class="ust-cubuk"' in body and b"<script" not in body, p
    # gelecek paneli sayfaları sentetik modda kapalı: gerçek dosya okunmaz
    for p in ("/ayrinti/bugun-model-vs-ben.html", "/ayrinti/boyle-devam-edersen.html"):
        r, body = req(server, "GET", p, headers={"Cookie": cookie})
        assert r.status == 200 and "örnek veri modunda kapalı".encode() in body, p
    assert req(server, "GET", "/ayrinti/baska.html", headers={"Cookie": cookie})[0].status == 404
    # veri haritası (sağlık sayıları içerir) sentetik modda kapalı: gerçek dosya okunmaz
    r, body = req(server, "GET", "/veri", headers={"Cookie": cookie})
    assert r.status == 200 and "örnek veri modunda kapalı".encode() in body



def test_ozet_api_http(server):
    cookie = login(server)[0].getheader("Set-Cookie").split(";")[0]
    r, body = req(server, "GET", "/api/ozet/bugun", headers={"Cookie": cookie})
    d = json.loads(body)
    assert r.status == 200 and len(d["gercek"]) == 97 and d["sentetik"]
    r, body = req(server, "GET", "/api/ozet/gun?g=2024-01-02", headers={"Cookie": cookie})
    assert r.status == 200 and json.loads(body)["g"] == "2024-01-02"
    assert req(server, "GET", "/api/ozet/gun?g=bozuk", headers={"Cookie": cookie})[0].status == 400
    assert req(server, "GET", "/api/ozet/gun?g=2999-01-01", headers={"Cookie": cookie})[0].status == 400
    r, body = req(server, "GET", "/static/ozet.js", headers={"Cookie": cookie})
    assert r.status == 200 and b"ozet-veri" in body


def test_ozet_gercek_mod_sifresiz_503(dbfile, tmp_path, monkeypatch):
    """Gerçek veri modu + şifre yok: oturum geçerli sayılsa bile / ve /api/ozet/* 503, gövdede veri yok."""
    monkeypatch.setenv("CFV_SITE_STATE", str(tmp_path / "bos"))
    app = App(Store(dbfile, Decisions(tmp_path / "d.sqlite"), require_synthetic=False), authmod.Auth())
    app.auth.valid = lambda tok: True            # oturum kontrolünü atla: kapı yine de kapalı olmalı
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for p in ("/", "/api/ozet/bugun", "/api/ozet/gun?g=2024-01-02"):
            r, body = req(port, "GET", p)
            assert r.status == 503 and len(body) < 40, p
    finally:
        httpd.shutdown()


def test_veri_haritasi_gercek_mod(dbfile, tmp_path, monkeypatch):
    """/veri: şifre varken ve oturumla CFV_SITE_VERI dosyası olduğu gibi, sıkı CSP ile; dosya yoksa 404; şifre yoksa kapalı."""
    sayfa = tmp_path / "veri.html"
    sayfa.write_text("<!doctype html><title>Veri haritası</title><p>sentetik 12 kayıt</p>", encoding="utf-8")
    monkeypatch.setenv("CFV_SITE_VERI", str(sayfa))
    a = authmod.Auth(tmp_path / "st")
    a.set_password(PW)
    app = App(Store(dbfile, Decisions(tmp_path / "d.sqlite"), require_synthetic=False), a)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r, body = req(port, "GET", "/veri")
        assert r.status in (303, 401) and b"sentetik" not in body              # oturumsuz: veri yok
        app.auth.valid = lambda tok: True
        r, body = req(port, "GET", "/veri")
        t = body.decode()
        assert r.status == 200 and t.startswith("<!doctype html>") and 'class="ust-cubuk"' in t   # kabuk çubuğu eklendi
        assert "<p>sentetik 12 kayıt</p>" in t and "<title>Veri haritası</title>" in t
        csp = r.getheader("Content-Security-Policy")
        assert "default-src 'none'" in csp and "script-src" not in csp and "no-store" in r.getheader("Cache-Control")
        sayfa.write_text("<!doctype html><p>yenilendi</p>", encoding="utf-8")
        assert b"<p>yenilendi</p>" in req(port, "GET", "/veri")[1]                  # önbellek yok
        sayfa.unlink()
        assert req(port, "GET", "/veri")[0].status == 404
        app.auth.configured = lambda: False                                        # şifre dosyası yok → kapalı
        sayfa.write_text("<p>sentetik</p>", encoding="utf-8")
        r, body = req(port, "GET", "/veri")
        assert b"sentetik" not in body
    finally:
        httpd.shutdown()


# ------------------------------------------------------------------ kişi eşleştirme kuyruğu
def test_kuyruk_etkiye_gore_ve_karar_geri_al(store, monkeypatch):
    from cfv_site import kuyruk
    monkeypatch.delenv("CFV_KIMLIK", raising=False)
    K = kuyruk.kartlar(store)
    turler = {x["tur"] for x in K["items"]}
    assert {"yuz", "instagram", "alias"} <= turler
    for t in ("yuz", "instagram", "alias"):          # her tür kendi içinde olay × güven sırasında
        skor = [x["etki"] * x["guven"] for x in K["items"] if x["tur"] == t]
        assert skor == sorted(skor, reverse=True)
    assert {x["tur"] for x in K["items"][:12]} >= {"yuz", "alias"}   # harmanlı: bir tür ötekini dibe itmez
    assert K["sayilar"]["yuz"] == len(kuyruk.kartlar(store, "yuz")["items"])
    y = next(x for x in K["items"] if x["tur"] == "yuz")
    assert y["b"]["kind"] == "yuz" and y["ozet"]["kirpik"] and y["a"]["person"] is not None
    a, b = (y["a"]["kind"], y["a"]["alias"]), (y["b"]["kind"], y["b"]["alias"])
    assert kuyruk.gecerli(store, a, b) and not kuyruk.gecerli(store, a, ("yuz", "YOK1"))
    i = store.decisions.add(a, b, "different")
    K2 = kuyruk.kartlar(store)
    assert y["id"] not in {x["id"] for x in K2["items"]}
    assert K2["son"][0]["karar_id"] == i and K2["son"][0]["karar"] == "different"
    assert store.decisions.undo(i)
    assert y["id"] in {x["id"] for x in kuyruk.kartlar(store)["items"]}
    with pytest.raises(ValueError):
        kuyruk.kartlar(store, "rehber")


def test_kuyruk_kimlik_sqlite_okur(store, tmp_path, monkeypatch):
    """cfv-kimlik'in aday tablosu varsa sentetik üretici değil o okunur (salt okunur)."""
    import sqlite3 as _sq
    from cfv_site import kuyruk
    m = store.model()
    a = m.members[next(iter(m.members))][0]
    p = tmp_path / "kimlik.sqlite"
    with _sq.connect(p) as c:
        c.execute("CREATE TABLE aday (id INTEGER PRIMARY KEY, tur, a_kind, a_alias, b_kind, b_alias, etki, guven, yontem, ozet)")
        c.execute("INSERT INTO aday VALUES (1,'yuz',?,?,'yuz','Z009',77,0.7,'test',?)",
                  (a[0], a[1], json.dumps({"kume": "Z009", "yuz_sayisi": 5, "kirpik": ["Z009/1.jpg"]})))
        c.execute("INSERT INTO aday VALUES (2,'yuz','whatsapp','yok@s','yuz','Z010',99,0.7,'test','{}')")  # kişi yok → atla
        c.execute("INSERT INTO aday VALUES (4,'yuz',?,?,'yuz','Z011',88,0.7,'test',?)",                   # kırpık yok → atla
                  (a[0], a[1], json.dumps({"kume": "Z011", "yuz_sayisi": 3})))
        al = next(x for x in kuyruk.kartlar(store, "alias")["items"])   # henüz CFV_KIMLIK yok
        c.execute("INSERT INTO aday VALUES (3,'alias',?,?,?,?,0,0,'',?)",
                  (al["a"]["kind"], al["a"]["alias"], al["b"]["kind"], al["b"]["alias"],
                   json.dumps({"ortak_grup": 3, "ayni_gun": 41, "ortak_kisi": -1, "metin": "serbest"})))
        al2 = kuyruk.kartlar(store, "alias")["items"][1]                 # aynı çift Instagram adayı olarak da gelir
        c.execute("INSERT INTO aday VALUES (5,'instagram',?,?,?,?,9,0.8,'ad',?)",
                  (al2["a"]["kind"], al2["a"]["alias"], al2["b"]["kind"], al2["b"]["alias"],
                   json.dumps({"gorunen_ad": "x", "dm": 4, "ortak_grup": 2})))
    monkeypatch.setenv("CFV_KIMLIK", str(p))
    ig = kuyruk.kartlar(store, "instagram")["items"]
    assert len(ig) == 1 and ig[0]["ozet"]["kanit"] == {"ortak_grup": 2}       # düz kanıt alanı kanit'e taşınır
    assert al2["id"] not in {x["id"] for x in kuyruk.kartlar(store)["items"]}  # ad kartı çift görünmez
    rid = store.decide((al2["a"]["kind"], al2["a"]["alias"]), (al2["b"]["kind"], al2["b"]["alias"]), "same")
    K = kuyruk.kartlar(store)
    assert not K["sayilar"]["instagram"] and rid in {x["karar_id"] for x in K["son"]}   # karar sonrası geri alınabilir
    store.decisions.undo(rid)
    ys = kuyruk.kartlar(store, "yuz")["items"]
    k = next(x for x in kuyruk.kartlar(store, "alias")["items"] if x["id"] == al["id"])
    assert k["ozet"]["kanit"] == {"ortak_grup": 3, "ayni_gun": 41}          # yalnız bilinen pozitif sayılar
    assert [x["b"]["alias"] for x in ys] == ["Z009"] and ys[0]["etki"] == 77
    assert kuyruk.gecerli(store, a, ("yuz", "Z009")) and not kuyruk.gecerli(store, a, ("yuz", "S001"))
    i = store.decisions.add(a, ("yuz", "Z009"), "same")
    with _sq.connect(p) as c:                                            # cfv-kimlik çözülen satırı siler
        c.execute("DELETE FROM aday WHERE id = 1")
    son = kuyruk.kartlar(store)["son"]
    assert any(x["karar_id"] == i and x["tur"] == "yuz" for x in son)      # yine geri alınabilir
    store.decisions.undo(i)


def test_kirpik_yol_kacisi_ve_izin(store, tmp_path, monkeypatch):
    from cfv_site import kuyruk
    assert kuyruk.kirpik(store, "../x/1.jpg") is None and kuyruk.kirpik(store, "S001/1.png") is None
    b, ct = kuyruk.kirpik(store, "S001/1.jpg")
    assert ct == "image/svg+xml" and b.startswith(b"<svg")
    # gerçek modda yalnız aday listesindeki kırpık sunulur
    kok = tmp_path / "kirpik"
    (kok / "Z009").mkdir(parents=True)
    (kok / "Z009" / "1.jpg").write_bytes(b"\xff\xd8jpg")
    (kok / "Z009" / "2.jpg").write_bytes(b"\xff\xd8jpg")
    monkeypatch.setenv("CFV_KIRPIK", str(kok))
    monkeypatch.setattr(store, "require_synthetic", False)
    monkeypatch.setattr(kuyruk, "adaylar", lambda s: [{"ozet": {"kirpik": ["Z009/1.jpg"]}}])
    assert kuyruk.kirpik(store, "Z009/1.jpg") == (b"\xff\xd8jpg", "image/jpeg")
    assert kuyruk.kirpik(store, "Z009/2.jpg") is None


def test_kuyruk_karar_http(server, store, monkeypatch):
    monkeypatch.delenv("CFV_KIMLIK", raising=False)
    cookie = login(server)[0].getheader("Set-Cookie").split(";")[0]
    H = {"Cookie": cookie, "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{server}"}
    K = json.loads(req(server, "GET", "/api/kuyruk?tur=instagram", headers={"Cookie": cookie})[1])
    x = K["items"][0]
    r, d = req(server, "POST", "/api/decision", json.dumps({"a": x["a"], "b": x["b"], "verdict": "same"}), H)
    assert r.status == 200 and json.loads(d)["id"]
    r, _ = req(server, "POST", "/api/decision", json.dumps({"a": x["a"], "b": {"kind": "instagram", "alias": "uydurma"},
                                                            "verdict": "same"}), H)
    assert r.status == 400
    r, _ = req(server, "GET", "/api/kirpik/S001/1.jpg", headers={"Cookie": cookie})
    assert r.status == 200 and "no-store" in r.getheader("Cache-Control")


def test_kararlar_kimlik_sqlite(dbfile, tmp_path, monkeypatch):
    """CFV_KIMLIK varsa kararlar kimlik.sqlite'a (cfv.kimlik.karar_yaz/geri_al); eski decisions.sqlite bir kez göçer."""
    from cfv import kimlik
    from cfv_site.decisions import KimlikKararlar, varsayilan
    eski = Decisions(tmp_path / "decisions.sqlite")
    a, b = ("contacts", "+1"), ("whatsapp", "1@s")
    i_eski = eski.add(a, b, "same")
    kp = tmp_path / "config" / "kimlik.sqlite"
    kimlik.open_kimlik(kp).close()
    monkeypatch.setenv("CFV_KIMLIK", str(kp))
    monkeypatch.setenv("CFV_SITE_DECISIONS", str(tmp_path / "decisions.sqlite"))
    assert isinstance(varsayilan(), Decisions)                                 # bayraksız: eski dosya
    monkeypatch.setenv("CFV_KIMLIK_KARAR", "1")
    K = varsayilan()
    assert isinstance(K, KimlikKararlar)
    e = K.effective()
    assert list(e.values())[0]["verdict"] == "same" and len(e) == 1          # göçtü
    i = K.add(b, a, "different")                                               # sıra fark etmez
    assert list(K.effective().values())[0]["id"] == i and K.version == 1
    assert K.undo(i) and not K.effective()                                     # önceki 'same' de karar_yaz'da geri alındı
    assert len(K.all()) == 2 and eski.all()[0]["id"] == i_eski                 # hiçbir satır silinmez; eski dosya kalır
    KimlikKararlar(kp, tmp_path / "decisions.sqlite")                          # yeniden açılış çift göç yapmaz
    assert len(K.all()) == 2
    s = Store(dbfile, K, require_synthetic=True)
    x = next(c for c in s.matches("pending")["items"])
    ka, kb = (x["a"]["kind"], x["a"]["alias"]), (x["b"]["kind"], x["b"]["alias"])
    rid = s.decide(ka, kb, "same")
    assert s.matches("same")["items"] and s.model().effective[ordered(ka, kb)]["id"] == rid
